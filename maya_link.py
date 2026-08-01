"""Maya-side operations the picker UI calls into.

Imports of `maya.cmds` are deferred to each function so this module is
importable outside Maya (its functions will raise at call time instead of
import time). UI code wraps calls in try/except for the standalone case.
"""

# Namespaces Maya always creates; never shown in the picker dropdown.
_BUILTIN_NAMESPACES = ("UI", "shared")

# Maya's 32-entry drawing-override "Index" color palette (the `overrideColor`
# / short `ovc` attribute, 0-31), as display RGB 0..1. Index 0 is the default
# / no-override slot; drawn here as neutral grey.
_OVERRIDE_COLORS = (
    (0.500, 0.500, 0.500),
    (0.000, 0.000, 0.000),
    (0.250, 0.250, 0.250),
    (0.600, 0.600, 0.600),
    (0.608, 0.000, 0.157),
    (0.000, 0.016, 0.373),
    (0.000, 0.000, 1.000),
    (0.000, 0.275, 0.094),
    (0.145, 0.000, 0.263),
    (0.780, 0.000, 0.780),
    (0.537, 0.278, 0.200),
    (0.243, 0.133, 0.122),
    (0.600, 0.145, 0.000),
    (1.000, 0.000, 0.000),
    (0.000, 1.000, 0.000),
    (0.000, 0.255, 0.600),
    (1.000, 1.000, 1.000),
    (1.000, 1.000, 0.000),
    (0.388, 0.863, 1.000),
    (0.263, 1.000, 0.635),
    (1.000, 0.686, 0.686),
    (0.890, 0.675, 0.475),
    (1.000, 1.000, 0.384),
    (0.000, 0.600, 0.325),
    (0.627, 0.412, 0.188),
    (0.620, 0.627, 0.188),
    (0.408, 0.627, 0.188),
    (0.188, 0.627, 0.365),
    (0.188, 0.627, 0.627),
    (0.188, 0.404, 0.627),
    (0.435, 0.188, 0.627),
    (0.627, 0.188, 0.412),
)


def _rgb_to_hex(rgb) -> str:
    r, g, b = (max(0.0, min(1.0, float(c))) for c in rgb)
    return "#{:02x}{:02x}{:02x}".format(round(r * 255), round(g * 255), round(b * 255))


def list_namespaces():
    """Top-level and nested user namespaces in the current scene. Names are
    returned as Maya reports them (no leading colon)."""
    from maya import cmds

    names = cmds.namespaceInfo(":", listOnlyNamespaces=True, recurse=True) or []
    return [n for n in names if n not in _BUILTIN_NAMESPACES]


def selection_namespace() -> str:
    """Namespace of the first selected node, or "" if the selection is empty
    or in the root namespace. Handles nested namespaces (returns the full
    prefix, e.g. 'rig:char1')."""
    from maya import cmds

    sel = cmds.ls(selection=True) or []
    if not sel:
        return ""
    return sel[0].rpartition(":")[0]


def select_nodes(names):
    """Select `names` in Maya, skipping any that don't exist. Returns the
    list of names that were missing so the caller can surface a warning."""
    from maya import cmds

    if not names:
        cmds.select(clear=True)
        return []
    existing = [n for n in names if cmds.objExists(n)]
    missing = [n for n in names if not cmds.objExists(n)]
    if existing:
        cmds.select(existing, replace=True)
    else:
        cmds.select(clear=True)
    return missing


def node_is_visible(name) -> bool:
    """Whether `name` is effectively visible in the viewport, accounting for
    its own and all ancestors' visibility (and display layers). A missing node
    is treated as visible, so an unresolved/bad name never hides a button."""
    from maya import cmds

    if not cmds.objExists(name):
        return True
    try:
        import maya.api.OpenMaya as om

        sel = om.MSelectionList()
        sel.add(name)
        return bool(sel.getDagPath(0).isVisible())
    except Exception:
        # Non-DAG node or query failure — fall back to the local visibility
        # flag; treat anything unreadable as visible.
        try:
            return bool(cmds.getAttr(name + ".visibility"))
        except Exception:
            return True


def selection_bare_names():
    """Return the bare names (no namespace) of every currently-selected
    node, in selection order. Used by the picker's property panel to
    populate a button's target list from the user's Maya selection."""
    from maya import cmds

    sel = cmds.ls(selection=True) or []
    return [n.rpartition(":")[2] for n in sel]


def selection_override_color():
    """Return the display override color of the first selected node's shape as
    a '#rrggbb' hex string, or None if there's no selection or no usable color.

    Reads the shape's drawing overrides: the RGB override (`overrideColorRGB`)
    when 'Use RGB Colors' is on, otherwise the index color (`overrideColor` /
    short `ovc`) mapped through Maya's 32-entry override palette."""
    from maya import cmds

    sel = cmds.ls(selection=True, long=True) or []
    if not sel:
        return None
    shape = _first_shape(sel[0])
    if shape is None:
        return None
    rgb = _shape_override_rgb(shape)
    return _rgb_to_hex(rgb) if rgb is not None else None


def _first_shape(node):
    """The node itself if it's a shape, else its first non-intermediate shape."""
    from maya import cmds

    if cmds.objectType(node, isAType="shape"):
        return node
    shapes = cmds.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True) or []
    return shapes[0] if shapes else None


def _shape_override_rgb(shape):
    """(r, g, b) 0..1 for a shape's drawing-override color, or None. RGB
    override wins when enabled; otherwise the index color is looked up."""
    from maya import cmds

    try:
        if cmds.getAttr(shape + ".overrideRGBColors"):
            return cmds.getAttr(shape + ".overrideColorRGB")[0]
    except Exception:
        pass
    try:
        idx = cmds.getAttr(shape + ".overrideColor")
    except Exception:
        return None
    if 0 <= idx < len(_OVERRIDE_COLORS):
        return _OVERRIDE_COLORS[idx]
    return None
