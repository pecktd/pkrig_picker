"""Picker data model.

A picker file is a JSON document describing a set of buttons; each button has
a 2D position, polygon outline, color, label, and the Maya node(s) it
selects when clicked. The same JSON is the source of truth for two views:
the PySide canvas and the in-scene polygon round-trip (push-to-Maya /
pull-from-Maya, planned for a later stage).

Keep this module Maya-free so it can be imported standalone for tests."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Tuple


FORMAT_VERSION = 1


@dataclass
class Button:
    id: str
    position: Tuple[float, float] = (0.0, 0.0)
    rotation: float = 0.0
    shape: List[Tuple[float, float]] = field(default_factory=list)
    color: str = "#888888"
    label: str = ""
    targets: List[str] = field(default_factory=list)
    # Multiplier applied to the auto-computed label font size (which scales
    # with the polygon height). 1.0 keeps the auto-default.
    text_scale: float = 1.0
    # Optional Python source run in Maya's __main__ namespace after the
    # button's targets are selected (view-mode click only).
    script: str = ""
    # Optional bare node name (namespace-resolved like `targets`). When set,
    # the button is only shown in view mode while that node is visible in the
    # Maya scene — e.g. hide a limb's FK buttons when the FK controls are
    # hidden. Empty means "always shown". Edit mode ignores this.
    vis_node: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "position": [self.position[0], self.position[1]],
            "rotation": self.rotation,
            "shape": [[p[0], p[1]] for p in self.shape],
            "color": self.color,
            "label": self.label,
            "targets": list(self.targets),
            "text_scale": self.text_scale,
            "script": self.script,
            "vis_node": self.vis_node,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Button":
        pos = data.get("position", (0.0, 0.0))
        return cls(
            id=data["id"],
            position=(float(pos[0]), float(pos[1])),
            rotation=float(data.get("rotation", 0.0)),
            shape=[(float(p[0]), float(p[1])) for p in data.get("shape", [])],
            color=data.get("color", "#888888"),
            label=data.get("label", ""),
            targets=list(data.get("targets", [])),
            text_scale=float(data.get("text_scale", 1.0)),
            script=data.get("script", ""),
            vis_node=data.get("vis_node", ""),
        )


@dataclass
class PickerDoc:
    buttons: List[Button] = field(default_factory=list)
    format_version: int = FORMAT_VERSION

    def to_dict(self) -> dict:
        return {
            "format_version": self.format_version,
            "buttons": [b.to_dict() for b in self.buttons],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PickerDoc":
        return cls(
            buttons=[Button.from_dict(b) for b in data.get("buttons", [])],
            format_version=int(data.get("format_version", FORMAT_VERSION)),
        )


def load(path) -> PickerDoc:
    with open(Path(path)) as f:
        return PickerDoc.from_dict(json.load(f))


def save(path, doc: PickerDoc) -> None:
    with open(Path(path), "w") as f:
        json.dump(doc.to_dict(), f, indent=2)


# --- Primitive shape factories ------------------------------------------
# Each returns a polygon outline as a list of (x, y) vertices, centered on
# (0, 0). Use these to construct `Button.shape`. Vertices are in
# mathematical convention (CCW with +Y up); QPainter doesn't care about
# winding, and a Maya-polygon round-trip can re-wind on its side.


def rectangle(width: float = 40.0, height: float = 24.0) -> List[Tuple[float, float]]:
    """Axis-aligned rectangle centered on origin. Returns 4 vertices."""
    hw, hh = width / 2.0, height / 2.0
    return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]


def regular_polygon(
    sides: int, radius: float, *, rotation_deg: float = 0.0
) -> List[Tuple[float, float]]:
    """Regular n-gon centered on origin with the given circumradius.

    `rotation_deg` rotates the whole polygon; with the default of 0, vertex
    0 lands at (radius, 0). Use `rotation_deg = 180 / sides` to put a flat
    edge on the right side instead of a vertex."""
    if sides < 3:
        raise ValueError(f"regular_polygon needs at least 3 sides, got {sides}")
    rot = math.radians(rotation_deg)
    step = 2 * math.pi / sides
    return [
        (radius * math.cos(rot + step * i), radius * math.sin(rot + step * i)) for i in range(sides)
    ]


def hexagon(radius: float = 20.0) -> List[Tuple[float, float]]:
    """Regular hexagon, oriented flat-top (top of the canvas is an edge,
    not a vertex)."""
    return regular_polygon(6, radius)


def octagon(radius: float = 22.0) -> List[Tuple[float, float]]:
    """Regular octagon, oriented with horizontal top/bottom edges (the
    half-step rotation puts edges instead of vertices on the cardinal
    axes)."""
    return regular_polygon(8, radius, rotation_deg=22.5)


def triangle(radius: float = 24.0) -> List[Tuple[float, float]]:
    """Equilateral triangle pointing up (vertex at the top, flat bottom
    edge)."""
    return regular_polygon(3, radius, rotation_deg=90.0)


def hexadecagon(radius: float = 24.0) -> List[Tuple[float, float]]:
    """Regular 16-sided polygon (near-circle), oriented with flat top/bottom
    edges."""
    return regular_polygon(16, radius, rotation_deg=180.0 / 16.0)


def plus(arm: float = 24.0, thickness: float = 16.0) -> List[Tuple[float, float]]:
    """Plus / cross ("+") outline centered on origin. `arm` is the reach from
    center to each tip; `thickness` is the width of the bars. Returns the 12
    vertices of the outline (clockwise)."""
    t = thickness / 2.0
    return [
        (-t, -arm), (t, -arm),  # bottom stem
        (t, -t), (arm, -t),     # right bar (lower)
        (arm, t), (t, t),       # right bar (upper)
        (t, arm), (-t, arm),    # top stem
        (-t, t), (-arm, t),     # left bar (upper)
        (-arm, -t), (-t, -t),   # left bar (lower)
    ]


def bounding_box(verts) -> Tuple[float, float, float, float]:
    """(min_x, min_y, max_x, max_y) of a vertex list. Raises on empty input."""
    xs = [x for x, _ in verts]
    ys = [y for _, y in verts]
    return min(xs), min(ys), max(xs), max(ys)


def fit_polygon_uniform(
    verts, target_center: Tuple[float, float], target_w: float, target_h: float
) -> List[Tuple[float, float]]:
    """Scale `verts` to fit a ``target_w`` x ``target_h`` box, uniformly (so a
    primitive keeps its aspect ratio) and re-centered on ``target_center``.

    Used when replacing a button's outline with a catalog shape: the new shape
    lands on the old one's footprint instead of the primitive's default size,
    so the button doesn't move or jump size. A zero source extent on an axis
    just drops that axis from the fit; if neither axis can scale, scale is 1."""
    min_x, min_y, max_x, max_y = bounding_box(verts)
    src_w, src_h = max_x - min_x, max_y - min_y

    scales = []
    if src_w > 1e-9 and target_w > 0:
        scales.append(target_w / src_w)
    if src_h > 1e-9 and target_h > 0:
        scales.append(target_h / src_h)
    scale = min(scales) if scales else 1.0

    src_cx, src_cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0
    tcx, tcy = target_center
    return [(tcx + scale * (x - src_cx), tcy + scale * (y - src_cy)) for x, y in verts]
