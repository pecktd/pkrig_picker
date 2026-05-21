"""ButtonItem — QGraphicsItem renders a Button's polygon, plus a
BoundingBox gizmo with 8 handles for non-uniform stretching while in
edit mode. Side handles stretch one axis; corner handles stretch both
(Shift locks aspect ratio). View mode keeps buttons selectable but not
movable, and hides the gizmo.
"""
from .. import schema as schema_mod
from .qt import QtCore, QtGui, QtWidgets, Qt


_FALLBACK_COLOR = QtGui.QColor("#888888")
_OUTLINE = QtGui.QColor(20, 20, 24)
_SELECT_OUTLINE = QtGui.QColor(255, 200, 60)
_HANDLE_FILL = QtGui.QColor(255, 200, 60)
_BBOX_LINE = QtGui.QColor(255, 200, 60)
_LIGHT_TEXT = QtGui.QColor(240, 240, 240)
_DARK_TEXT = QtGui.QColor(20, 20, 24)
_MIN_SIZE = 4.0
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
        self.setAcceptHoverEvents(True)
        self.setPos(QtCore.QPointF(button.position[0], button.position[1]))
        self.setRotation(button.rotation)
        self._rebuild_polygon()
        self._gizmo = BoundingBox(self)
        self._gizmo.setVisible(False)
        # Set in mousePressEvent when Shift was held; read in
        # mouseReleaseEvent to suppress Qt's default release-time
        # selection-clearing (which would otherwise undo additive
        # Shift-click by deselecting every other button).
        self._shift_press = False
        self._hovered = False

    def _rebuild_polygon(self) -> None:
        self._polygon = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in self.button.shape])
        self._bounding = self._polygon.boundingRect().adjusted(-2, -2, 2, 2)

    def set_shape(self, new_shape) -> None:
        """Replace the polygon vertices (called by the bounding-box handles)."""
        self.prepareGeometryChange()
        self.button.shape = [(float(x), float(y)) for x, y in new_shape]
        self._rebuild_polygon()
        self.update()
        if self._gizmo.isVisible():
            self._gizmo.refresh()

    def set_edit_mode(self, on: bool) -> None:
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsMovable, on)
        self._update_gizmo_visibility()

    def _update_gizmo_visibility(self) -> None:
        scene = self.scene()
        edit_mode = bool(getattr(scene, "edit_mode", False))
        visible = bool(self.isSelected()) and edit_mode
        self._gizmo.setVisible(visible)
        if visible:
            self._gizmo.refresh()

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
        if self._hovered:
            color = color.lighter(110)  # ~10% brighter on cursor hover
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

    def mousePressEvent(self, event):
        scene = self.scene()
        edit_mode = bool(getattr(scene, "edit_mode", False))
        is_left = event.button() == Qt.LeftButton
        mods = event.modifiers()
        shift_only = (
            is_left
            and bool(mods & Qt.ShiftModifier)
            and not bool(mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))
        )

        # Shift+click: add this button to the picker selection without
        # disturbing the others. Qt's default for Shift on a graphics
        # item is to behave like a plain click (selection is replaced);
        # Ctrl is the toggle. Handle Shift here so it extends instead.
        if shift_only and scene is not None:
            self._shift_press = True
            already_selected = self.isSelected()
            self.setSelected(True)
            event.accept()
            if (
                not edit_mode
                and already_selected
                and hasattr(scene, "apply_view_mode_action")
            ):
                # No selection change (we were already in the set), so
                # the scene's `selectionChanged` flush won't fire — run
                # the view-mode action for this button manually so the
                # click still re-selects its targets / re-runs its script.
                scene.apply_view_mode_action([self])
            return

        self._shift_press = False

        # Plain left-click: in view mode, re-fire the action when the
        # click doesn't change the selection (e.g. clicking the sole
        # already-selected button) — `selectionChanged` is silent in
        # that case, but the user still expects the script to run.
        plain_left = is_left and mods == Qt.NoModifier
        before = set(scene.selectedItems()) if scene is not None else set()
        super().mousePressEvent(event)
        if not edit_mode and plain_left and scene is not None:
            after = set(scene.selectedItems())
            if after == before and hasattr(scene, "apply_view_mode_action"):
                scene.apply_view_mode_action([self])

    def mouseReleaseEvent(self, event):
        # Qt's default release handler also clears every OTHER selected
        # item when the release has no Ctrl modifier and the item didn't
        # move — that would undo our additive Shift-click. Suppress the
        # default for the release that pairs with a Shift-press.
        if self._shift_press and event.button() == Qt.LeftButton:
            self._shift_press = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def hoverEnterEvent(self, event):
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def itemChange(self, change, value):
        if change == QtWidgets.QGraphicsItem.ItemPositionHasChanged:
            self.button.position = (self.pos().x(), self.pos().y())
            scene = self.scene()
            # PickerScene defines a `button_moved` signal; avoid importing
            # it here to keep the module-level dependency one-directional.
            if scene is not None and hasattr(scene, "button_moved"):
                scene.button_moved.emit(self)
        elif change == QtWidgets.QGraphicsItem.ItemSelectedHasChanged:
            self._update_gizmo_visibility()
        return super().itemChange(change, value)


class BoundingBox(QtWidgets.QGraphicsItem):
    """Dashed AABB around the button's polygon with 8 stretch handles.

    Child of the ButtonItem so it inherits the button's transform.
    Non-selectable and shape() is empty so clicks pass through to the
    button (or to a handle child) rather than getting eaten by the box."""

    # (dx, dy) ∈ {-1, 0, +1}², excluding (0, 0). Determines which sides of
    # the bounding rect the handle drags.
    _HANDLES = [
        (-1, -1), (0, -1), (+1, -1),
        (-1,  0),          (+1,  0),
        (-1, +1), (0, +1), (+1, +1),
    ]

    def __init__(self, button_item: "ButtonItem"):
        super().__init__(button_item)
        self.button_item = button_item
        self.setZValue(10)
        self.setAcceptedMouseButtons(Qt.NoButton)  # pass clicks through
        self._rect = QtCore.QRectF()
        self.handles = [Handle(self, dx, dy) for dx, dy in self._HANDLES]
        self.refresh()

    def refresh(self) -> None:
        """Recompute the AABB from the button's polygon and reposition handles."""
        verts = self.button_item.button.shape
        self.prepareGeometryChange()
        if not verts:
            self._rect = QtCore.QRectF()
        else:
            xs = [v[0] for v in verts]
            ys = [v[1] for v in verts]
            self._rect = QtCore.QRectF(
                QtCore.QPointF(min(xs), min(ys)),
                QtCore.QPointF(max(xs), max(ys)),
            )
        for h in self.handles:
            h.refresh_position(self._rect)
        self.update()

    def rect(self) -> QtCore.QRectF:
        return QtCore.QRectF(self._rect)

    def boundingRect(self) -> QtCore.QRectF:
        pad = Handle.SIZE
        return self._rect.adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QtGui.QPainterPath:
        return QtGui.QPainterPath()

    def paint(self, painter, option, widget=None):
        if self._rect.isNull():
            return
        pen = QtGui.QPen(_BBOX_LINE)
        pen.setStyle(Qt.DashLine)
        pen.setWidthF(1.0)
        pen.setCosmetic(True)  # constant on-screen width regardless of zoom
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(self._rect)


class Handle(QtWidgets.QGraphicsItem):
    """One of 8 bounding-box handles. (dx, dy) ∈ {-1, 0, +1}² (excluding
    (0, 0)) names which sides this handle drags:
      dx=-1 left, dx=+1 right, dx=0 no x effect
      dy=-1 top,  dy=+1 bottom, dy=0 no y effect

    Side handles (one of dx/dy is 0) stretch one axis. Corner handles
    stretch both axes. Modifiers:
      Shift  — lock aspect ratio (corner handles only)
      Ctrl   — anchor at the bbox's center instead of the opposite edge
               (so the rect grows/shrinks symmetrically)
    Modifiers stack: Ctrl+Shift on a corner = uniform scale from center."""

    SIZE = 8.0

    _CURSORS = {
        (-1, -1): Qt.SizeFDiagCursor,
        ( 0, -1): Qt.SizeVerCursor,
        (+1, -1): Qt.SizeBDiagCursor,
        (-1,  0): Qt.SizeHorCursor,
        (+1,  0): Qt.SizeHorCursor,
        (-1, +1): Qt.SizeBDiagCursor,
        ( 0, +1): Qt.SizeVerCursor,
        (+1, +1): Qt.SizeFDiagCursor,
    }

    def __init__(self, bbox: BoundingBox, dx: int, dy: int):
        super().__init__(bbox)
        self.bbox = bbox
        self.dx = dx
        self.dy = dy
        self.setZValue(11)
        self.setCursor(self._CURSORS[(dx, dy)])
        self._initial_rect = None
        self._initial_shape = None

    def refresh_position(self, rect: QtCore.QRectF) -> None:
        if rect.isNull():
            self.setPos(0.0, 0.0)
            return
        cx = (rect.left() + rect.right()) / 2.0
        cy = (rect.top() + rect.bottom()) / 2.0
        x = rect.left() if self.dx == -1 else (rect.right() if self.dx == +1 else cx)
        y = rect.top() if self.dy == -1 else (rect.bottom() if self.dy == +1 else cy)
        self.setPos(x, y)

    def boundingRect(self) -> QtCore.QRectF:
        s = self.SIZE / 2.0
        return QtCore.QRectF(-s, -s, self.SIZE, self.SIZE)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setBrush(QtGui.QBrush(_HANDLE_FILL))
        pen = QtGui.QPen(_OUTLINE, 1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawRect(self.boundingRect())

    def mousePressEvent(self, event):
        # Cache the pre-drag state so each move computes the new shape
        # from the original (no error accumulation across move events).
        self._initial_rect = self.bbox.rect()
        self._initial_shape = list(self.bbox.button_item.button.shape)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._initial_rect is None:
            return
        local = self.bbox.mapFromScene(event.scenePos())
        old = self._initial_rect
        new_left, new_right = old.left(), old.right()
        new_top, new_bottom = old.top(), old.bottom()

        if self.dx == -1:
            new_left = min(local.x(), old.right() - _MIN_SIZE)
        elif self.dx == +1:
            new_right = max(local.x(), old.left() + _MIN_SIZE)
        if self.dy == -1:
            new_top = min(local.y(), old.bottom() - _MIN_SIZE)
        elif self.dy == +1:
            new_bottom = max(local.y(), old.top() + _MIN_SIZE)

        mods = event.modifiers()
        from_center = bool(mods & Qt.ControlModifier)
        lock_aspect = bool(mods & Qt.ShiftModifier) and self.dx != 0 and self.dy != 0

        if from_center:
            cx = (old.left() + old.right()) / 2.0
            cy = (old.top() + old.bottom()) / 2.0
            # Mirror the moved edge(s) about the old center so the rect
            # grows/shrinks symmetrically.
            if self.dx == -1:
                new_right = 2.0 * cx - new_left
            elif self.dx == +1:
                new_left = 2.0 * cx - new_right
            if self.dy == -1:
                new_bottom = 2.0 * cy - new_top
            elif self.dy == +1:
                new_top = 2.0 * cy - new_bottom
            if new_right - new_left < _MIN_SIZE:
                new_left, new_right = cx - _MIN_SIZE / 2.0, cx + _MIN_SIZE / 2.0
            if new_bottom - new_top < _MIN_SIZE:
                new_top, new_bottom = cy - _MIN_SIZE / 2.0, cy + _MIN_SIZE / 2.0

        if lock_aspect:
            new_left, new_top, new_right, new_bottom = _lock_aspect(
                old, new_left, new_top, new_right, new_bottom,
                self.dx, self.dy, from_center=from_center,
            )

        new_rect = QtCore.QRectF(
            QtCore.QPointF(new_left, new_top),
            QtCore.QPointF(new_right, new_bottom),
        )
        new_shape = _remap_vertices(self._initial_shape, old, new_rect)
        self.bbox.button_item.set_shape(new_shape)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._initial_rect = None
        self._initial_shape = None
        event.accept()


def _remap_vertices(shape, old: QtCore.QRectF, new: QtCore.QRectF):
    """Linearly remap each (x, y) from `old`'s AABB into `new`'s AABB.
    Each axis is scaled independently with the opposite edge as anchor —
    i.e. dragging the right edge keeps the left edge fixed."""
    ow, oh = old.width(), old.height()
    if ow <= 0.0 or oh <= 0.0:
        return list(shape)
    sx = new.width() / ow
    sy = new.height() / oh
    return [
        (new.left() + (x - old.left()) * sx,
         new.top()  + (y - old.top())  * sy)
        for x, y in shape
    ]


def _lock_aspect(old, new_left, new_top, new_right, new_bottom, dx, dy, from_center=False):
    """Adjust one of the two dragged axes so the new rect matches the
    old rect's aspect ratio. Re-anchors at the opposite corner by
    default, or at `old`'s center if `from_center` is true."""
    ow, oh = old.width(), old.height()
    if ow <= 0.0 or oh <= 0.0:
        return new_left, new_top, new_right, new_bottom
    new_w = new_right - new_left
    new_h = new_bottom - new_top
    aspect = ow / oh
    # Pick whichever axis the user has dragged "further" (in proportional
    # terms) and conform the other axis to it.
    if abs(new_w - ow) * oh >= abs(new_h - oh) * ow:
        new_h = max(_MIN_SIZE, new_w / aspect)
    else:
        new_w = max(_MIN_SIZE, new_h * aspect)
    if from_center:
        cx = (old.left() + old.right()) / 2.0
        cy = (old.top() + old.bottom()) / 2.0
        new_left = cx - new_w / 2.0
        new_right = cx + new_w / 2.0
        new_top = cy - new_h / 2.0
        new_bottom = cy + new_h / 2.0
    else:
        if dx == -1:
            new_left = new_right - new_w
        else:
            new_right = new_left + new_w
        if dy == -1:
            new_top = new_bottom - new_h
        else:
            new_bottom = new_top + new_h
    return new_left, new_top, new_right, new_bottom
