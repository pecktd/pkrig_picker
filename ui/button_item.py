"""ButtonItem — QGraphicsItem that renders a Button's polygon, plus
ResizeHandles (corner/right-edge/bottom-edge) that scale the polygon
about its own center while in edit mode. View mode keeps buttons
selectable but not movable, and hides the handles.
"""

import math

from .. import schema as schema_mod
from .qt import QtCore, QtGui, QtWidgets, Qt


_FALLBACK_COLOR = QtGui.QColor("#888888")
_OUTLINE = QtGui.QColor(20, 20, 24)
_SELECT_OUTLINE = QtGui.QColor(255, 200, 60)
_HANDLE_FILL = QtGui.QColor(255, 200, 60)
_LIGHT_TEXT = QtGui.QColor(240, 240, 240)
_DARK_TEXT = QtGui.QColor(20, 20, 24)
_MIN_SCALE = 0.1
_MIN_FONT_PT = 6.0
_MAX_FONT_PT = 14.0


def _text_color_for(fill: QtGui.QColor) -> QtGui.QColor:
    """Pick black-ish or white-ish text based on the fill's perceived
    luminance (ITU-R BT.601 weights)."""
    lum = 0.299 * fill.red() + 0.587 * fill.green() + 0.114 * fill.blue()
    return _DARK_TEXT if lum > 140 else _LIGHT_TEXT


class ButtonItem(QtWidgets.QGraphicsItem):
    def __init__(self, button: schema_mod.Button, parent=None):
        super().__init__(parent)
        self.button = button
        # Selectable in both modes; movable only in edit mode (toggled via
        # set_edit_mode). Geometry-change notifications keep button.position
        # in sync as the user drags.
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsSelectable, True)
        self.setFlag(QtWidgets.QGraphicsItem.ItemSendsGeometryChanges, True)
        # Hover shows a tooltip listing the assigned control(s); recomputed on
        # each hover so it always reflects live edits and the current namespace.
        self.setAcceptHoverEvents(True)
        self.setPos(QtCore.QPointF(button.position[0], button.position[1]))
        self.setRotation(button.rotation)
        self._rebuild_polygon()
        # Three resize handles: corner = uniform, right-middle = horizontal,
        # bottom-middle = vertical. Each scales symmetrically about the center.
        self._handles = [
            ResizeHandle(self, ResizeHandle.AXIS_XY),
            ResizeHandle(self, ResizeHandle.AXIS_X),
            ResizeHandle(self, ResizeHandle.AXIS_Y),
        ]
        for handle in self._handles:
            handle.setVisible(False)

    def _rebuild_polygon(self) -> None:
        self._polygon = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in self.button.shape])
        self._bounding = self._polygon.boundingRect().adjusted(-2, -2, 2, 2)

    def set_shape(self, new_shape) -> None:
        """Replace the polygon vertices (called by the resize handles)."""
        self.prepareGeometryChange()
        self.button.shape = [(float(x), float(y)) for x, y in new_shape]
        self._rebuild_polygon()
        self.update()
        # Keep every handle anchored to the resized polygon, not just the one
        # being dragged.
        for handle in self._handles:
            handle.refresh_position()

    def set_edit_mode(self, on: bool) -> None:
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsMovable, on)
        self._update_handle_visibility()

    def _update_handle_visibility(self) -> None:
        scene = self.scene()
        edit_mode = bool(getattr(scene, "edit_mode", False))
        # With 2+ buttons selected the group SelectionBox handles the scaling,
        # so the per-button handles hide to keep the view uncluttered.
        count = scene.selected_button_count() if hasattr(scene, "selected_button_count") else 1
        visible = bool(self.isSelected()) and edit_mode and count < 2
        for handle in self._handles:
            handle.setVisible(visible)
            if visible:
                handle.refresh_position()

    def hoverEnterEvent(self, event):
        self.setToolTip(self._tooltip_text())
        super().hoverEnterEvent(event)

    def _tooltip_text(self) -> str:
        """The button's assigned control(s), one per line, resolved through
        the scene's namespace so it matches what a click will select."""
        targets = self.button.targets
        if not targets:
            return "(no control assigned)"
        scene = self.scene()
        if scene is not None and hasattr(scene, "resolve_target"):
            targets = [scene.resolve_target(t) for t in targets]
        return "\n".join(targets)

    def boundingRect(self) -> QtCore.QRectF:
        return self._bounding

    def shape(self) -> QtGui.QPainterPath:
        path = QtGui.QPainterPath()
        path.addPolygon(self._polygon)
        path.closeSubpath()
        return path

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
        color = QtGui.QColor(self.button.color) if self.button.color else _FALLBACK_COLOR
        if not color.isValid():
            color = _FALLBACK_COLOR
        outline = _SELECT_OUTLINE if self.isSelected() else _OUTLINE
        pen = QtGui.QPen(outline)
        pen.setWidthF(2.0 if self.isSelected() else 1.0)
        painter.setPen(pen)
        painter.setBrush(QtGui.QBrush(color))
        painter.drawPolygon(self._polygon)

        text = self.button.label
        if text:
            rect = self._polygon.boundingRect()
            font = painter.font()
            base = max(_MIN_FONT_PT, min(rect.height() * 0.4, _MAX_FONT_PT))
            size = max(_MIN_FONT_PT, base * self.button.text_scale)
            font.setPointSizeF(size)
            painter.setFont(font)
            painter.setPen(QtGui.QPen(_text_color_for(color)))
            painter.drawText(rect, Qt.AlignCenter, text)

    def itemChange(self, change, value):
        if change == QtWidgets.QGraphicsItem.ItemPositionChange:
            scene = self.scene()
            if (
                scene is not None
                and getattr(scene, "snap_to_grid", False)
                and getattr(scene, "edit_mode", False)
                and not getattr(scene, "_suppress_snap", False)
            ):
                g = getattr(scene, "grid_size", 20)
                value = QtCore.QPointF(round(value.x() / g) * g, round(value.y() / g) * g)
            return value
        if change == QtWidgets.QGraphicsItem.ItemPositionHasChanged:
            self.button.position = (self.pos().x(), self.pos().y())
        elif change == QtWidgets.QGraphicsItem.ItemSelectedHasChanged:
            self._update_handle_visibility()
        return super().itemChange(change, value)


class ResizeHandle(QtWidgets.QGraphicsItem):
    """Small square handle that scales the parent button's polygon.

    Three axes, each anchored to a local-coord edge and scaling symmetrically
    about the button's center (vertices are multiplied by the drag ratio):

    - ``AXIS_XY`` — corner (max_x, max_y): uniform scale.
    - ``AXIS_X``  — right-middle (max_x, 0): horizontal scale.
    - ``AXIS_Y``  — bottom-middle (0, max_y): vertical scale.

    Math is done in the button's *local* frame (via ``mapFromScene``), so an
    axis handle scales along the button's own axes even when it's rotated."""

    SIZE = 10.0

    AXIS_XY = "xy"
    AXIS_X = "x"
    AXIS_Y = "y"

    _CURSORS = {
        AXIS_XY: Qt.SizeFDiagCursor,
        AXIS_X: Qt.SizeHorCursor,
        AXIS_Y: Qt.SizeVerCursor,
    }

    def __init__(self, button_item: ButtonItem, axis: str = AXIS_XY):
        super().__init__(button_item)
        self.button_item = button_item
        self.axis = axis
        # Render above the parent so it stays visible on top.
        self.setZValue(10)
        self.setCursor(self._CURSORS.get(axis, Qt.SizeFDiagCursor))
        self._initial_local = None
        self._initial_shape = None
        self.refresh_position()

    def refresh_position(self) -> None:
        verts = self.button_item.button.shape
        if not verts:
            self.setPos(0.0, 0.0)
            return
        mx = max(v[0] for v in verts)
        my = max(v[1] for v in verts)
        if self.axis == self.AXIS_X:
            self.setPos(mx, 0.0)
        elif self.axis == self.AXIS_Y:
            self.setPos(0.0, my)
        else:
            self.setPos(mx, my)

    def boundingRect(self) -> QtCore.QRectF:
        s = self.SIZE / 2.0
        return QtCore.QRectF(-s, -s, self.SIZE, self.SIZE)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setBrush(QtGui.QBrush(_HANDLE_FILL))
        painter.setPen(QtGui.QPen(_OUTLINE, 1.0))
        painter.drawRect(self.boundingRect())

    def mousePressEvent(self, event):
        # Open an undo snapshot for the resize; the scene commits it on release
        # (covers the case where the handle sits outside the button polygon, so
        # the scene's own press wouldn't have started the interaction).
        scene = self.scene()
        if scene is not None and hasattr(scene, "begin_interaction"):
            scene.begin_interaction()
        self._initial_local = self.button_item.mapFromScene(event.scenePos())
        self._initial_shape = list(self.button_item.button.shape)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._initial_shape is None:
            return
        scene_pos = event.scenePos()
        # Snap the drag point to the grid so the button scales in grid-aligned
        # steps (same gating as the move snap: edit mode + snap enabled).
        scene = self.scene()
        if (
            scene is not None
            and getattr(scene, "snap_to_grid", False)
            and getattr(scene, "edit_mode", False)
        ):
            g = getattr(scene, "grid_size", 20)
            scene_pos = QtCore.QPointF(round(scene_pos.x() / g) * g, round(scene_pos.y() / g) * g)
        local = self.button_item.mapFromScene(scene_pos)
        ix, iy = self._initial_local.x(), self._initial_local.y()

        if self.axis == self.AXIS_X:
            factor = self._ratio(local.x(), ix)
            new_shape = [(x * factor, y) for x, y in self._initial_shape]
        elif self.axis == self.AXIS_Y:
            factor = self._ratio(local.y(), iy)
            new_shape = [(x, y * factor) for x, y in self._initial_shape]
        else:
            factor = self._ratio(math.hypot(local.x(), local.y()), math.hypot(ix, iy))
            new_shape = [(x * factor, y * factor) for x, y in self._initial_shape]

        self.button_item.set_shape(new_shape)
        event.accept()

    @staticmethod
    def _ratio(current: float, initial: float) -> float:
        """Scale factor for a drag from `initial` to `current`, floored at
        _MIN_SCALE. Guards a near-zero start distance."""
        if abs(initial) < 1e-6:
            return 1.0
        return max(_MIN_SCALE, current / initial)

    def mouseReleaseEvent(self, event):
        scene = self.scene()
        if scene is not None and hasattr(scene, "end_interaction"):
            scene.end_interaction()
        self._initial_local = None
        self._initial_shape = None
        event.accept()


def _scale_ratio(current: float, initial: float) -> float:
    """Scale factor for a drag from `initial` to `current`, floored at
    _MIN_SCALE. Guards a near-zero start distance."""
    if abs(initial) < 1e-6:
        return 1.0
    return max(_MIN_SCALE, current / initial)


class SelectionBox(QtWidgets.QGraphicsItem):
    """Transient group-scale gizmo drawn around 2+ selected buttons.

    Not a document object — the scene creates/destroys it as the selection
    changes (see PickerScene._update_selection_gizmo). Its handles scale every
    selected button about the group center. Transparent to mouse clicks (except
    its child handles) so the buttons under it stay selectable."""

    def __init__(self):
        super().__init__()
        self.setZValue(20)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._w = 0.0
        self._h = 0.0
        self._targets = []
        self._handles = [
            SelectionHandle(self, SelectionHandle.AXIS_XY),
            SelectionHandle(self, SelectionHandle.AXIS_X),
            SelectionHandle(self, SelectionHandle.AXIS_Y),
        ]

    def set_targets(self, items) -> None:
        """Frame `items`: fit the box to their combined bounding rect and move
        the handles to the new corners/edges."""
        self._targets = list(items)
        rect = None
        for it in items:
            r = it.sceneBoundingRect()
            rect = QtCore.QRectF(r) if rect is None else rect.united(r)
        if rect is None:
            return
        self.prepareGeometryChange()
        self.setPos(rect.center())
        self._w = rect.width()
        self._h = rect.height()
        for handle in self._handles:
            handle.refresh_position()
        self.update()

    def targets(self):
        return self._targets

    def half(self):
        return self._w / 2.0, self._h / 2.0

    def boundingRect(self) -> QtCore.QRectF:
        hw, hh = self.half()
        m = SelectionHandle.SIZE
        return QtCore.QRectF(-hw - m, -hh - m, self._w + 2 * m, self._h + 2 * m)

    def paint(self, painter, option, widget=None):
        hw, hh = self.half()
        painter.setPen(QtGui.QPen(_SELECT_OUTLINE, 0, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QtCore.QRectF(-hw, -hh, self._w, self._h))


class SelectionHandle(QtWidgets.QGraphicsItem):
    """A scale handle on the group SelectionBox. Scales every selected button
    about the box center — both position and shape — along its axis:

    - ``AXIS_XY`` — corner: uniform.  ``AXIS_X`` — right edge: horizontal.
      ``AXIS_Y`` — bottom edge: vertical."""

    SIZE = 10.0

    AXIS_XY = "xy"
    AXIS_X = "x"
    AXIS_Y = "y"

    _CURSORS = {
        AXIS_XY: Qt.SizeFDiagCursor,
        AXIS_X: Qt.SizeHorCursor,
        AXIS_Y: Qt.SizeVerCursor,
    }

    def __init__(self, box: SelectionBox, axis: str):
        super().__init__(box)
        self.box = box
        self.axis = axis
        self.setZValue(21)
        self.setCursor(self._CURSORS.get(axis, Qt.SizeFDiagCursor))
        self._initial = None
        self.refresh_position()

    def refresh_position(self) -> None:
        hw, hh = self.box.half()
        if self.axis == self.AXIS_X:
            self.setPos(hw, 0.0)
        elif self.axis == self.AXIS_Y:
            self.setPos(0.0, hh)
        else:
            self.setPos(hw, hh)

    def boundingRect(self) -> QtCore.QRectF:
        s = self.SIZE / 2.0
        return QtCore.QRectF(-s, -s, self.SIZE, self.SIZE)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setBrush(QtGui.QBrush(_HANDLE_FILL))
        painter.setPen(QtGui.QPen(_OUTLINE, 1.0))
        painter.drawRect(self.boundingRect())

    def mousePressEvent(self, event):
        scene = self.scene()
        if scene is not None:
            if hasattr(scene, "begin_interaction"):
                scene.begin_interaction()
            # Suppress each button's own move-snap; we snap the group drag point
            # instead, so per-button snapping doesn't distort the scale.
            scene._suppress_snap = True
        center = self.box.scenePos()
        snapshot = [(t, t.pos(), list(t.button.shape)) for t in self.box.targets()]
        self._initial = (event.scenePos(), center, snapshot)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._initial is None:
            return
        cursor0, center, snapshot = self._initial
        pos = event.scenePos()
        scene = self.scene()
        if (
            scene is not None
            and getattr(scene, "snap_to_grid", False)
            and getattr(scene, "edit_mode", False)
        ):
            g = getattr(scene, "grid_size", 20)
            pos = QtCore.QPointF(round(pos.x() / g) * g, round(pos.y() / g) * g)

        dx0, dy0 = cursor0.x() - center.x(), cursor0.y() - center.y()
        dx, dy = pos.x() - center.x(), pos.y() - center.y()
        if self.axis == self.AXIS_X:
            fx, fy = _scale_ratio(dx, dx0), 1.0
        elif self.axis == self.AXIS_Y:
            fx, fy = 1.0, _scale_ratio(dy, dy0)
        else:
            f = _scale_ratio(math.hypot(dx, dy), math.hypot(dx0, dy0))
            fx = fy = f

        for target, p0, shape0 in snapshot:
            target.setPos(
                center.x() + (p0.x() - center.x()) * fx,
                center.y() + (p0.y() - center.y()) * fy,
            )
            target.set_shape([(x * fx, y * fy) for x, y in shape0])
        self.box.set_targets([t for t, _p, _s in snapshot])
        event.accept()

    def mouseReleaseEvent(self, event):
        scene = self.scene()
        if scene is not None:
            if hasattr(scene, "end_interaction"):
                scene.end_interaction()
            scene._suppress_snap = False
        self._initial = None
        event.accept()
