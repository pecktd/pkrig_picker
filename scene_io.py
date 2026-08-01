"""Push picker buttons to / pull from Maya as flat polygon meshes on Z=0.

The picker stores geometry in canvas coords (Y-down, Qt convention) while
Maya is Y-up — so the bridge flips Y in both directions to keep the
top-of-canvas matching the top of Maya's front view.

Each button becomes one transform with a single-face polygon child,
parented under a `picker_canvas` group. The polygon's mesh shape is
flagged double-sided (with backface culling off) so the polygon shows
from both +Z and -Z without needing duplicate geometry. The transform's
name is the button id; non-geometric attrs (color, label, targets,
script, text_scale) ride along as JSON on a custom `pickerData` string
attribute, so a round-trip through Maya preserves them. The label is
*also* mirrored onto a dedicated `pickerLabel` string attribute so
animators can edit it directly in the Attribute Editor; on pull, the
dedicated attribute wins over the JSON copy.

Each button also gets its own lambert + shading engine (named
`picker_<id>_mat` / `picker_<id>_matSG`, both tagged with a `pickerOwned`
attribute) so users can tweak colors using Maya's standard shader tools
(Attribute Editor, Hypershade). On pull, the shader's `.color` wins;
the JSON metadata is a fallback for buttons whose shader has been
deleted manually.

A button outline is a single closed polygon, so pull reconstructs the mesh's
ordered boundary loop from its border edges. Reshaping a face in Maya — moving
boundary points, splitting a boundary edge to add points, or inserting interior
edge loops — still pulls back as the right outline (interior verts are dropped).

Limitations:
- One outline per button: a mesh with a hole or several disjoint boundary
  loops can't be represented, so pull falls back to reading vertices in index
  order for it (best effort).
- Only the Z rotation of each transform is preserved (the picker is flat).
"""

from __future__ import annotations

import json
from typing import List, Optional, Tuple

from . import schema as schema_mod


DEFAULT_GROUP = "picker_canvas"
META_ATTR = "pickerData"
LABEL_ATTR = "pickerLabel"
OWNED_ATTR = "pickerOwned"


# --- Pure-Python coord helpers (Maya-free; tested in isolation) ----------


def canvas_to_maya_pos(canvas_pos) -> Tuple[float, float, float]:
    """Canvas (Y-down) -> Maya world (Y-up), Z is always 0."""
    return (float(canvas_pos[0]), -float(canvas_pos[1]), 0.0)


def maya_to_canvas_pos(maya_pos) -> Tuple[float, float]:
    """Maya world (X, Y, Z) -> canvas (X, -Y). Z is dropped."""
    return (float(maya_pos[0]), -float(maya_pos[1]))


def canvas_to_maya_verts(verts) -> List[Tuple[float, float, float]]:
    return [(float(x), -float(y), 0.0) for x, y in verts]


def maya_to_canvas_verts(verts) -> List[Tuple[float, float]]:
    """Each entry may be (x, y) or (x, y, z); only x and y are used."""
    return [(float(v[0]), -float(v[1])) for v in verts]


def parse_polyinfo_ids(lines) -> "dict":
    """Turn ``polyInfo`` output into ``{component_id: [ids]}``.

    Each line looks like ``"EDGE 3: 3 4 "`` — a leading token and index before
    the colon, then the connected ids after it. Non-numeric tokens are skipped,
    so the leading label never leaks into the ids."""
    out = {}
    for line in lines or []:
        head, _, rest = line.partition(":")
        parts = head.split()
        if len(parts) < 2:
            continue
        try:
            idx = int(parts[1])
        except ValueError:
            continue
        ids = []
        for tok in rest.split():
            try:
                ids.append(int(tok))
            except ValueError:
                pass
        out[idx] = ids
    return out


def order_boundary_loop(edge_to_verts, border_edge_ids) -> "Optional[List[int]]":
    """Order the boundary edges into a single closed vertex loop.

    ``edge_to_verts`` maps an edge id to its two vertex ids; ``border_edge_ids``
    is the subset lying on the mesh border. Returns the boundary vertex ids in
    walk order, or None when they don't form exactly one clean loop (a hole, a
    branch, or a disjoint second outline) — which one button can't represent."""
    adj = {}
    for eid in border_edge_ids:
        pair = edge_to_verts.get(eid)
        if not pair or len(pair) < 2:
            return None
        a, b = pair[0], pair[1]
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    if not adj:
        return None
    # A single closed loop means every boundary vertex has exactly two boundary
    # neighbours. Anything else isn't a lone outline.
    if any(len(nbrs) != 2 for nbrs in adj.values()):
        return None

    start = min(adj)
    order = [start]
    prev, cur = None, start
    while True:
        a, b = adj[cur]
        nxt = a if a != prev else b
        if nxt == start:
            break
        order.append(nxt)
        prev, cur = cur, nxt
        if len(order) > len(adj):  # adjacency didn't close cleanly
            return None
    # The loop must cover every boundary vertex; a shorter walk means a second,
    # disjoint outline exists — which one button can't hold.
    if len(order) != len(adj):
        return None
    return order


def hex_to_rgb_floats(hex_str: str) -> Tuple[float, float, float]:
    """'#88ccff' -> (0.533, 0.8, 1.0). Falls back to mid-grey on bad input."""
    s = (hex_str or "").lstrip("#")
    if len(s) != 6:
        return (0.5, 0.5, 0.5)
    try:
        return (
            int(s[0:2], 16) / 255.0,
            int(s[2:4], 16) / 255.0,
            int(s[4:6], 16) / 255.0,
        )
    except ValueError:
        return (0.5, 0.5, 0.5)


def rgb_floats_to_hex(rgb) -> str:
    """(0.5, 0.5, 0.5) -> '#808080'. Clamps each channel to 0-255."""

    def _channel(v):
        return max(0, min(255, int(round(float(v) * 255))))

    return f"#{_channel(rgb[0]):02x}{_channel(rgb[1]):02x}{_channel(rgb[2]):02x}"


# --- Push / Pull (Maya-dependent) ----------------------------------------


def push_to_scene(doc: schema_mod.PickerDoc, group_name: str = DEFAULT_GROUP) -> str:
    """Recreate `group_name` in the current Maya scene, with one mesh per
    button (each with its own lambert shader). Returns the group's name."""
    from maya import cmds

    _delete_picker_owned_nodes()
    if cmds.objExists(group_name):
        cmds.delete(group_name)
    group = cmds.group(empty=True, name=group_name)

    for btn in doc.buttons:
        if len(btn.shape) < 3:
            continue
        verts = canvas_to_maya_verts(btn.shape)
        tr = cmds.polyCreateFacet(p=verts, ch=False)[0]
        # Render-side double-sidedness: the mesh stays a single face, but
        # the shape's display flags make Maya draw both sides.
        shapes = cmds.listRelatives(tr, shapes=True, type="mesh") or []
        if shapes:
            cmds.setAttr(f"{shapes[0]}.doubleSided", True)
            cmds.setAttr(f"{shapes[0]}.backfaceCulling", 0)
        tr = cmds.rename(tr, btn.id)
        parented = cmds.parent(tr, group)
        tr = parented[0] if isinstance(parented, list) else parented

        cmds.xform(tr, translation=canvas_to_maya_pos(btn.position))
        # Y-flip changes the rotation direction. Qt's setRotation rotates
        # CW (Y-down); Maya rotates CCW around +Z (right-hand, Y-up). The
        # negation keeps visual orientation consistent on both sides.
        cmds.xform(tr, rotation=(0.0, 0.0, -btn.rotation))

        _assign_picker_shader(tr, btn.id, hex_to_rgb_floats(btn.color))

        # Dedicated label attr so animators can edit it from the Attribute
        # Editor and the change rides back through pull.
        cmds.addAttr(tr, longName=LABEL_ATTR, dataType="string")
        cmds.setAttr(f"{tr}.{LABEL_ATTR}", btn.label, type="string")

        meta = {
            "label": btn.label,
            "color": btn.color,
            "targets": list(btn.targets),
            "script": btn.script,
            "text_scale": btn.text_scale,
        }
        cmds.addAttr(tr, longName=META_ATTR, dataType="string")
        cmds.setAttr(f"{tr}.{META_ATTR}", json.dumps(meta), type="string")

    return group


def _boundary_loop_local(transform) -> "Optional[List]":
    """The mesh's outer outline as ordered local-space (x, y, z) points, walked
    from its border edges (see order_boundary_loop). None when the border isn't
    one clean loop, so the caller falls back to index order."""
    from maya import cmds

    edge_to_verts = parse_polyinfo_ids(cmds.polyInfo(transform, edgeToVertex=True))
    edge_to_faces = parse_polyinfo_ids(cmds.polyInfo(transform, edgeToFace=True))
    if not edge_to_verts or not edge_to_faces:
        return None

    # A border edge touches exactly one real face; Maya lists the missing
    # neighbour as a negative id (or omits it), so count only non-negative ones.
    border = {
        eid for eid, faces in edge_to_faces.items() if len([f for f in faces if f >= 0]) == 1
    }
    order = order_boundary_loop(edge_to_verts, border)
    if not order:
        return None

    return [
        cmds.xform(f"{transform}.vtx[{i}]", q=True, translation=True, objectSpace=True)
        for i in order
    ]


def pull_from_scene(group_name: str = DEFAULT_GROUP) -> schema_mod.PickerDoc:
    """Read every mesh under `group_name` back into a PickerDoc, then
    delete the group and all `pickerOwned` shader nodes so the round-trip
    leaves the scene clean. Returns an empty doc if the group didn't
    exist. (Maya's undo will recover the deletion.)"""
    from maya import cmds

    doc = schema_mod.PickerDoc()
    if not cmds.objExists(group_name):
        return doc

    children = cmds.listRelatives(group_name, children=True, type="transform", fullPath=True) or []
    for tr in children:
        shapes = cmds.listRelatives(tr, shapes=True, type="mesh") or []
        if not shapes:
            continue
        try:
            n_verts = cmds.polyEvaluate(tr, vertex=True)
        except Exception:
            continue
        if not isinstance(n_verts, int) or n_verts < 3:
            continue

        # Prefer the ordered boundary loop so a face reshaped or split in Maya
        # still pulls back as the right outline; fall back to index order for a
        # mesh whose border isn't one clean loop.
        local = _boundary_loop_local(tr)
        if local is None:
            local = [
                cmds.xform(f"{tr}.vtx[{i}]", q=True, translation=True, objectSpace=True)
                for i in range(n_verts)
            ]
        shape = maya_to_canvas_verts(local)

        # Parent-relative transform — the group's own xform is the picker's
        # frame, so moving the group in Maya doesn't shift every button.
        tpos = cmds.xform(tr, q=True, translation=True) or [0.0, 0.0, 0.0]
        rrot = cmds.xform(tr, q=True, rotation=True) or [0.0, 0.0, 0.0]
        position = maya_to_canvas_pos(tpos)
        rotation = -float(rrot[2])

        meta = {}
        if cmds.attributeQuery(META_ATTR, node=tr, exists=True):
            raw = cmds.getAttr(f"{tr}.{META_ATTR}") or ""
            try:
                meta = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                meta = {}

        # Shader color wins; fall back to JSON metadata if no shader.
        shader_color = _shader_color_hex(shapes[0])
        color = shader_color if shader_color is not None else meta.get("color", "#888888")

        # Dedicated label attr wins over JSON, so Maya-side edits round-trip.
        if cmds.attributeQuery(LABEL_ATTR, node=tr, exists=True):
            label = cmds.getAttr(f"{tr}.{LABEL_ATTR}") or ""
        else:
            label = meta.get("label", "")

        button_id = tr.rpartition("|")[2]  # strip the full path
        btn = schema_mod.Button(
            id=button_id,
            position=position,
            rotation=rotation,
            shape=shape,
            color=color,
            label=label,
            targets=list(meta.get("targets", [])),
            text_scale=float(meta.get("text_scale", 1.0)),
            script=meta.get("script", ""),
        )
        doc.buttons.append(btn)

    # Clean up: drop the group (and its mesh children) plus any
    # picker-owned shaders / shading engines now that the data is in `doc`.
    cmds.delete(group_name)
    _delete_picker_owned_nodes()

    return doc


# --- Shader helpers ------------------------------------------------------


def _assign_picker_shader(transform: str, button_id: str, rgb) -> None:
    """Create a lambert + shading engine, color it, tag both with the
    OWNED_ATTR, and assign to `transform`."""
    from maya import cmds

    shader_name = f"picker_{button_id}_mat"
    sg_name = f"picker_{button_id}_matSG"
    shader = cmds.shadingNode("lambert", asShader=True, name=shader_name)
    cmds.setAttr(f"{shader}.color", rgb[0], rgb[1], rgb[2], type="double3")
    sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=sg_name)
    cmds.connectAttr(f"{shader}.outColor", f"{sg}.surfaceShader", force=True)
    cmds.sets(transform, edit=True, forceElement=sg)

    for node in (shader, sg):
        if not cmds.attributeQuery(OWNED_ATTR, node=node, exists=True):
            cmds.addAttr(node, longName=OWNED_ATTR, attributeType="bool")
        cmds.setAttr(f"{node}.{OWNED_ATTR}", True)


def _shader_color_hex(shape: str) -> Optional[str]:
    """Hex color of the lambert (or any shader exposing `.color`) assigned
    to `shape`, or None if there's no shader or no readable color attr."""
    from maya import cmds

    sgs = cmds.listConnections(shape, type="shadingEngine") or []
    if not sgs:
        return None
    shaders = cmds.listConnections(f"{sgs[0]}.surfaceShader") or []
    if not shaders:
        return None
    shader = shaders[0]
    if not cmds.attributeQuery("color", node=shader, exists=True):
        return None
    try:
        rgb = cmds.getAttr(f"{shader}.color")
    except Exception:
        return None
    if isinstance(rgb, list) and rgb:
        rgb = rgb[0]
    if not (isinstance(rgb, (list, tuple)) and len(rgb) >= 3):
        return None
    return rgb_floats_to_hex(rgb)


def _delete_picker_owned_nodes() -> None:
    """Delete every shader / shading engine tagged with `pickerOwned`.

    Runs at the start of push so re-pushing replaces (not accumulates)
    picker-owned material nodes. We never touch nodes that don't carry
    the tag, so user-made shaders are safe."""
    from maya import cmds

    candidates = cmds.ls(type=("lambert", "shadingEngine")) or []
    to_delete = []
    for node in candidates:
        if not cmds.attributeQuery(OWNED_ATTR, node=node, exists=True):
            continue
        try:
            if cmds.getAttr(f"{node}.{OWNED_ATTR}"):
                to_delete.append(node)
        except Exception:
            pass
    if to_delete:
        cmds.delete(to_delete)
