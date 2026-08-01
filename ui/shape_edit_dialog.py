"""ShapeEditDialog — a modal popup that lets the user reshape a button's
outline by dragging its individual vertices (CVs).

Move-only: the CV count always matches the button's current shape; there's
no way to add or remove vertices here (use "Replace shape" for that). The
dialog never touches the real button directly — callers read the edited
points back via ``result_shape()`` after ``exec_()`` returns Accepted and
apply them through ``PickerScene.apply_edited_shape`` so the change
participates in the normal undo stack.

CVs are individually draggable, but also support rubber-band / shift-click
multi-selection (Qt moves every selected handle together when you drag one).
Selecting 2+ CVs shows a dashed bounding box with three scale handles
(corner = uniform, edges = per-axis) around just that selection, mirroring
the group-scale gizmo used for multi-button selections on the main canvas —
select all the CVs to scale the whole shape. An optional grid snap
constrains both individual CV drags and the box's scale drag to even steps.
"""

import math
from typing import List, Tuple

from .button_item import _FALLBACK_COLOR, _HANDLE_FILL, _OUTLINE, _SELECT_OUTLINE, _scale_ratio
from .qt import QtCore, QtGui, QtWidgets, Qt


_GRID_SIZE = 10.0
_GRID_COLOR = QtGui.QColor(60, 60, 66)
_BOX_MARGIN = 16.0  # keeps the bounding box's corner handles clear of corner CVs


class _CvHandle(QtWidgets.QGraphicsEllipseItem):
    """A draggable, selectable vertex. Reports every move to the owning
    scene so the outline polygon (and the group bounding box) stay in sync."""

    RADIUS = 2.5

    def __init__(self, owner: "_ShapeEditScene", index: int, x: float, y: float):
        super().__init__(-self.RADIUS, -self.RADIUS, self.RADIUS * 2, self.RADIUS * 2)
        self._owner = owner
        self.index = index
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsSelectable, True)
        self.setFlag(QtWidgets.QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setZValue(10)
        self.setBrush(QtGui.QBrush(_HANDLE_FILL))
        self.setPen(QtGui.QPen(_OUTLINE, 1.0))
        self.setCursor(Qt.SizeAllCursor)
        self.setPos(x, y)

    def itemChange(self, change, value):
        if change == QtWidgets.QGraphicsItem.ItemPositionChange:
            if self._owner.snap_to_grid and not self._owner._suppress_snap:
                g = self._owner.grid_size
                value = QtCore.QPointF(round(value.x() / g) * g, round(value.y() / g) * g)
            return value
        if change == QtWidgets.QGraphicsItem.ItemPositionHasChanged:
            self._owner.handle_moved(self.index)
        return super().itemChange(change, value)


class _ShapeEditScene(QtWidgets.QGraphicsScene):
    """Holds the filled outline, one `_CvHandle` per vertex (in order), and
    a `_ShapeBoundsBox` group-scale gizmo that wraps whichever CVs are
    currently selected (hidden while fewer than two are selected)."""

    def __init__(self, shape: List[Tuple[float, float]], color: str, parent=None):
        super().__init__(parent)
        fill = QtGui.QColor(color) if color else _FALLBACK_COLOR
        if not fill.isValid():
            fill = _FALLBACK_COLOR

        self.snap_to_grid: bool = True
        self.grid_size: float = _GRID_SIZE
        # True while the bounds box's scale handle is dragging: suppresses each
        # CV's own snap (the box snaps the drag point once instead) and defers
        # the box's own refresh until release, so it doesn't fight the drag.
        self._suppress_snap: bool = False

        self._outline = QtWidgets.QGraphicsPolygonItem()
        self._outline.setBrush(QtGui.QBrush(fill))
        self._outline.setPen(QtGui.QPen(_OUTLINE, 1.0))
        self.addItem(self._outline)

        # Built before the handles so handle_moved (fired by setPos below,
        # even during construction) has something to check.
        self._bounds_box = None

        # Seed the handles at the shape's exact original vertices — grid snap
        # only applies to subsequent user drags, not to opening the dialog.
        self._suppress_snap = True
        self._handles: List[_CvHandle] = []
        for i, (x, y) in enumerate(shape):
            handle = _CvHandle(self, i, x, y)
            self.addItem(handle)
            self._handles.append(handle)
        self._suppress_snap = False

        self._bounds_box = _ShapeBoundsBox(self)
        self.addItem(self._bounds_box)
        self.selectionChanged.connect(self._update_bounds_box)

        self._rebuild_outline()
        self._update_bounds_box()

    def handle_moved(self, index: int) -> None:
        self._rebuild_outline()
        if self._bounds_box is not None and not self._bounds_box.is_dragging():
            self._bounds_box.refresh()

    def _update_bounds_box(self) -> None:
        """Re-target the bounds box at whichever CVs are currently selected;
        hides it when fewer than two are selected (nothing to group-scale)."""
        if self._bounds_box is None:
            return
        selected = [h for h in self._handles if h.isSelected()]
        self._bounds_box.set_targets(selected)

    def _rebuild_outline(self) -> None:
        self._outline.setPolygon(QtGui.QPolygonF([h.pos() for h in self._handles]))

    def current_shape(self) -> List[Tuple[float, float]]:
        """The edited vertices, in original order."""
        return [(h.pos().x(), h.pos().y()) for h in self._handles]

    def set_snap_to_grid(self, enabled: bool) -> None:
        self.snap_to_grid = bool(enabled)
        self.update()

    def apply_scale_from_snapshot(self, snapshot, center: QtCore.QPointF, fx: float, fy: float) -> None:
        """Move every ``(handle, original_pos)`` in `snapshot` to `factor`
        scale about `center`. Shared by the bounds-box scale handles and
        directly unit-testable without simulating mouse events."""
        for handle, p0 in snapshot:
            handle.setPos(
                center.x() + (p0.x() - center.x()) * fx,
                center.y() + (p0.y() - center.y()) * fy,
            )

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        if not self.snap_to_grid:
            return
        g = self.grid_size
        left = int(rect.left()) - (int(rect.left()) % g)
        top = int(rect.top()) - (int(rect.top()) % g)
        lines = []
        x = left
        while x < rect.right():
            lines.append(QtCore.QLineF(x, rect.top(), x, rect.bottom()))
            x += g
        y = top
        while y < rect.bottom():
            lines.append(QtCore.QLineF(rect.left(), y, rect.right(), y))
            y += g
        painter.setPen(QtGui.QPen(_GRID_COLOR, 0))
        painter.drawLines(lines)


class _ShapeBoundsBox(QtWidgets.QGraphicsItem):
    """Dashed bounding box wrapping whichever CVs are currently selected
    (hidden while fewer than two are selected), with three scale handles.
    Mirrors `SelectionBox`/`SelectionHandle` in button_item.py, which does the
    same job for a multi-button selection on the main canvas.

    Inflated by `_BOX_MARGIN` past the selection's true bounding rect so its
    corner/edge handles don't sit exactly on top of a CV at that corner."""

    def __init__(self, owner: "_ShapeEditScene"):
        super().__init__()
        self.owner = owner
        self.setZValue(20)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._w = 0.0
        self._h = 0.0
        self._dragging = False
        self._targets: List[_CvHandle] = []
        self._scale_handles = [
            _ShapeScaleHandle(self, _ShapeScaleHandle.AXIS_XY),
            _ShapeScaleHandle(self, _ShapeScaleHandle.AXIS_X),
            _ShapeScaleHandle(self, _ShapeScaleHandle.AXIS_Y),
        ]
        self.setVisible(False)

    def set_targets(self, handles: List["_CvHandle"]) -> None:
        """Re-target the box at `handles` (the selected CVs). Hides it when
        fewer than two are given — a single CV has nothing to bound."""
        self._targets = list(handles)
        if len(self._targets) < 2:
            self.setVisible(False)
            return
        self.setVisible(True)
        self.refresh()

    def refresh(self) -> None:
        if len(self._targets) < 2:
            return
        xs = [h.pos().x() for h in self._targets]
        ys = [h.pos().y() for h in self._targets]
        rect = QtCore.QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        rect = rect.adjusted(-_BOX_MARGIN, -_BOX_MARGIN, _BOX_MARGIN, _BOX_MARGIN)
        self.prepareGeometryChange()
        self.setPos(rect.center())
        self._w = rect.width()
        self._h = rect.height()
        for handle in self._scale_handles:
            handle.refresh_position()
        self.update()

    def is_dragging(self) -> bool:
        return self._dragging

    def half(self):
        return self._w / 2.0, self._h / 2.0

    def boundingRect(self) -> QtCore.QRectF:
        hw, hh = self.half()
        m = _ShapeScaleHandle.SIZE
        return QtCore.QRectF(-hw - m, -hh - m, self._w + 2 * m, self._h + 2 * m)

    def paint(self, painter, option, widget=None):
        hw, hh = self.half()
        painter.setPen(QtGui.QPen(_SELECT_OUTLINE, 0, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QtCore.QRectF(-hw, -hh, self._w, self._h))


class _ShapeScaleHandle(QtWidgets.QGraphicsItem):
    """A scale handle on the `_ShapeBoundsBox`. Scales every targeted
    (selected) CV about the box center along its axis: ``AXIS_XY`` (corner)
    uniform, ``AXIS_X`` (right edge) horizontal, ``AXIS_Y`` (bottom edge)
    vertical."""

    SIZE = 10.0

    AXIS_XY = "xy"
    AXIS_X = "x"
    AXIS_Y = "y"

    _CURSORS = {
        AXIS_XY: Qt.SizeFDiagCursor,
        AXIS_X: Qt.SizeHorCursor,
        AXIS_Y: Qt.SizeVerCursor,
    }

    def __init__(self, box: _ShapeBoundsBox, axis: str):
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
        owner = self.box.owner
        self.box._dragging = True
        # Suppress each CV's own move-snap; we snap the group drag point
        # instead, so per-vertex snapping doesn't distort the scale.
        owner._suppress_snap = True
        center = self.box.scenePos()
        snapshot = [(h, h.pos()) for h in self.box._targets]
        self._initial = (event.scenePos(), center, snapshot)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._initial is None:
            return
        cursor0, center, snapshot = self._initial
        pos = event.scenePos()
        owner = self.box.owner
        if owner.snap_to_grid:
            g = owner.grid_size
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

        owner.apply_scale_from_snapshot(snapshot, center, fx, fy)
        self.box.refresh()
        event.accept()

    def mouseReleaseEvent(self, event):
        owner = self.box.owner
        owner._suppress_snap = False
        self.box._dragging = False
        self.box.refresh()
        self._initial = None
        event.accept()


class ShapeEditDialog(QtWidgets.QDialog):
    """Modal CV editor for one button's outline. Apply commits, Cancel (or
    closing the dialog) discards — neither touches the button itself; the
    caller applies ``result_shape()`` only when ``exec_()`` returns
    Accepted."""

    def __init__(self, shape: List[Tuple[float, float]], color: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Button Shape")
        self.resize(360, 420)

        self._scene = _ShapeEditScene(shape, color)
        self._view = QtWidgets.QGraphicsView(self._scene)
        self._view.setRenderHint(QtGui.QPainter.Antialiasing)
        self._view.setDragMode(QtWidgets.QGraphicsView.RubberBandDrag)
        # Qt's RubberBandDrag auto-scrolls the viewport to reveal more scene
        # when the drag nears the edge — with no scrollable range beyond the
        # fitted frame (scene rect pinned in _fit_view) there's nowhere for
        # that to scroll to, so a marquee can no longer push the shape out of
        # frame. Hiding the bars just avoids a flicker of an unusable one.
        self._view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._fit_pending = True

        hint = QtWidgets.QLabel(
            "Drag CVs to reshape (rubber-band or Shift-click to select several). "
            "With 2+ CVs selected, drag the box handles to scale just that "
            "selection — select them all to scale the whole shape. Then Apply."
        )
        hint.setWordWrap(True)

        self._chk_snap = QtWidgets.QCheckBox("Snap to grid")
        self._chk_snap.setChecked(self._scene.snap_to_grid)
        self._chk_snap.toggled.connect(self._scene.set_snap_to_grid)

        button_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        button_box.button(QtWidgets.QDialogButtonBox.Ok).setText("Apply")
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self._chk_snap)
        layout.addWidget(self._view)
        layout.addWidget(button_box)

    def showEvent(self, event):
        super().showEvent(event)
        if self._fit_pending:
            self._fit_pending = False
            self._fit_view()

    def _fit_view(self) -> None:
        rect = self._scene.itemsBoundingRect()
        if rect.isEmpty():
            return
        # The frame is fixed here and never re-fit later (see setSceneRect
        # below), so the margin has to anticipate the *widest* thing that can
        # still appear after this point: selecting every CV shows the bounds
        # box wrapping the whole outline, whose handles sit _BOX_MARGIN plus
        # their own half-size past it — well past a lone CV handle's radius.
        margin = max(_CvHandle.RADIUS * 4, _BOX_MARGIN + _ShapeScaleHandle.SIZE)
        framed = rect.adjusted(-margin, -margin, margin, margin)
        # Pin the scene rect to the fitted frame so there's no scrollable
        # range beyond it — see the comment in __init__ on why.
        self._scene.setSceneRect(framed)
        self._view.fitInView(framed, Qt.KeepAspectRatio)

    def result_shape(self) -> List[Tuple[float, float]]:
        """The edited vertices. Only meaningful when ``result()`` is
        ``QtWidgets.QDialog.Accepted``."""
        return self._scene.current_shape()
