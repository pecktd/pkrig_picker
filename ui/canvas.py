"""PickerCanvas — QGraphicsScene + QGraphicsView.

Pan with middle mouse, zoom with wheel. Right-click opens an "Add button"
submenu of primitive shapes; selecting one creates a button at the
right-click position.
"""

from typing import Callable, Dict, List, Optional, Tuple

from .. import schema as schema_mod
from .button_item import ButtonItem, SelectionBox
from .qt import QtCore, QtGui, QtWidgets, Qt
from .shape_edit_dialog import ShapeEditDialog


_SCENE_RECT = QtCore.QRectF(-2000, -2000, 4000, 4000)
_BG_COLOR = QtGui.QColor(36, 36, 40)
_GRID_COLOR = QtGui.QColor(60, 60, 66)
_AXIS_COLOR = QtGui.QColor(96, 96, 108)  # x=0 / y=0 reference lines, brighter than the grid
GRID_SIZE = 20


# Catalog of primitive shapes shown in the right-click menu. Each entry maps
# a label -> (no-arg factory returning a polygon outline, default fill color).
# Extend this dict to add new primitives.
ShapeFactory = Callable[[], List[Tuple[float, float]]]

SHAPE_CATALOG: Dict[str, Tuple[ShapeFactory, str]] = {
    "rectangle": (lambda: schema_mod.rectangle(40.0, 24.0), "#88aacc"),
    "triangle": (lambda: schema_mod.triangle(24.0), "#cccc88"),
    "hexagon": (lambda: schema_mod.hexagon(20.0), "#cc8866"),
    "octagon": (lambda: schema_mod.octagon(22.0), "#88cc88"),
    "hexadecagon": (lambda: schema_mod.hexadecagon(24.0), "#88cccc"),
    "plus": (lambda: schema_mod.plus(24.0, 16.0), "#cc88cc"),
}


class PickerScene(QtWidgets.QGraphicsScene):
    """Holds the current picker document and one ButtonItem per button."""

    # Emits the currently-selected ButtonItem instances (no particular
    # order; subscribers typically take the last for "what to show in the
    # property panel").
    selection_changed = QtCore.Signal(list)

    # Emits the (normalized) namespace when it's auto-detected from the Maya
    # selection because a click's targets didn't resolve — lets the toolbar
    # combo follow along. Payload is "" for the root namespace.
    namespace_auto_set = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSceneRect(_SCENE_RECT)
        self.setBackgroundBrush(QtGui.QBrush(_BG_COLOR))
        self._doc: schema_mod.PickerDoc = schema_mod.PickerDoc()
        # Default to view mode so the app opens read-only for animators.
        self.edit_mode: bool = False
        # Grid snap for authoring: buttons snap to a grid while dragged in
        # edit mode, and the grid is drawn behind them. Only active in edit
        # mode (view mode stays clean for animators). Mirrors node_graph.
        self.snap_to_grid: bool = True
        self.grid_size: int = GRID_SIZE
        self._suppress_snap: bool = False  # true while applying exact positions
        # Namespace prefix applied to button.targets before selecting them
        # in Maya. Empty string means "use bare names" (root namespace).
        self._namespace: str = ""
        # Coalesce rapid selectionChanged fires (e.g. rubber-band) into a
        # single trailing update — otherwise scripts on selected buttons
        # would run once per item added.
        self._update_pending: bool = False
        self.selectionChanged.connect(self._schedule_selection_update)

        # Snapshot-based undo: each mutating op pushes the pre-change doc dict.
        # Simple and robust for small picker docs (full serialize/restore).
        self._undo_stack: list = []
        self._redo_stack: list = []
        self._undo_limit: int = 100
        # Holds a pre-change snapshot during a drag (move/resize) so the whole
        # interaction collapses to one undo step; committed on mouse release.
        self._interaction_snapshot = None
        # Transient group-scale gizmo shown when 2+ buttons are selected.
        self._selection_box = None

        # Polls Maya so buttons linked to a node's visibility (Button.vis_node)
        # hide/show live as that node is toggled (e.g. IK/FK switches). Only
        # does work in view mode and only when some button is actually linked,
        # so it's cheap when the feature is unused. See refresh_visibility.
        self._vis_timer = QtCore.QTimer(self)
        self._vis_timer.setInterval(400)
        self._vis_timer.timeout.connect(self.refresh_visibility)
        self._vis_timer.start()

    def get_doc(self) -> schema_mod.PickerDoc:
        return self._doc

    def set_doc(self, doc: schema_mod.PickerDoc) -> None:
        """Replace the current doc and rebuild the scene's items to match.
        Clears the undo history (you can't undo across a load)."""
        self._load_doc(doc)
        self._undo_stack.clear()
        self._redo_stack.clear()

    def _load_doc(self, doc: schema_mod.PickerDoc) -> None:
        """Swap in `doc` and rebuild items, without touching undo history."""
        self.clear()
        # clear() deleted the gizmo item; drop the dangling reference.
        self._selection_box = None
        self._doc = doc
        for btn in doc.buttons:
            self._add_button_item(btn)

    # --- Undo / redo ------------------------------------------------------

    def push_undo(self) -> None:
        """Record the current doc as an undo point, before a mutating op.
        Clears the redo stack (a new edit forks history)."""
        self._undo_stack.append(self._doc.to_dict())
        if len(self._undo_stack) > self._undo_limit:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def begin_interaction(self) -> None:
        """Snapshot before a drag (move/resize) so the whole gesture is one
        undo step. No-op if a snapshot is already open."""
        if self._interaction_snapshot is None:
            self._interaction_snapshot = self._doc.to_dict()

    def end_interaction(self) -> None:
        """Commit the drag snapshot as an undo point if anything changed."""
        snap = self._interaction_snapshot
        self._interaction_snapshot = None
        if snap is not None and snap != self._doc.to_dict():
            self._undo_stack.append(snap)
            if len(self._undo_stack) > self._undo_limit:
                self._undo_stack.pop(0)
            self._redo_stack.clear()

    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._doc.to_dict())
        self._load_doc(schema_mod.PickerDoc.from_dict(self._undo_stack.pop()))
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._doc.to_dict())
        self._load_doc(schema_mod.PickerDoc.from_dict(self._redo_stack.pop()))
        return True

    def set_edit_mode(self, on: bool) -> None:
        self.edit_mode = bool(on)
        for item in self.items():
            if isinstance(item, ButtonItem):
                item.set_edit_mode(self.edit_mode)
        self._update_selection_gizmo()
        # The grid only shows in edit mode; repaint so it appears/disappears.
        self.update()
        # Entering edit mode reveals every button; leaving it re-applies the
        # visibility links immediately (don't wait for the next poll tick).
        self.refresh_visibility()

    def refresh_visibility(self) -> None:
        """Show/hide buttons per their `vis_node` link. Edit mode always shows
        everything (so hidden-linked buttons stay editable); view mode hides a
        button whose linked node is hidden in Maya."""
        items = [it for it in self.items() if isinstance(it, ButtonItem)]
        if self.edit_mode or not any(it.button.vis_node for it in items):
            for it in items:
                if not it.isVisible():
                    it.setVisible(True)
            return
        try:
            from .. import maya_link
        except ImportError:
            # Standalone PySide test — no Maya to query; keep everything shown.
            return
        for it in items:
            node = it.button.vis_node
            if not node:
                it.setVisible(True)
                continue
            try:
                visible = maya_link.node_is_visible(self.resolve_target(node))
            except Exception:
                visible = True
            it.setVisible(visible)

    # --- Grid & snap ------------------------------------------------------

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        # Authoring aid only: no grid in view mode, or when snap is off.
        if not (self.snap_to_grid and self.edit_mode):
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

        # x=0 / y=0 origin lines, drawn on top of the grid as a placement
        # reference. Only the ones crossing the visible rect are drawn.
        axis = []
        if rect.left() <= 0 <= rect.right():
            axis.append(QtCore.QLineF(0, rect.top(), 0, rect.bottom()))
        if rect.top() <= 0 <= rect.bottom():
            axis.append(QtCore.QLineF(rect.left(), 0, rect.right(), 0))
        if axis:
            painter.setPen(QtGui.QPen(_AXIS_COLOR, 0))
            painter.drawLines(axis)

    def set_snap_to_grid(self, enabled: bool) -> None:
        # Affects future drags; existing buttons aren't yanked onto the grid —
        # drag them to snap. Repaint so the grid appears/disappears.
        self.snap_to_grid = bool(enabled)
        self.update()

    def _snap_point(self, x, y):
        g = self.grid_size
        return (round(x / g) * g, round(y / g) * g)

    def set_namespace(self, ns: str) -> None:
        ns = (ns or "").strip()
        # ":" is the UI shorthand for "no namespace"; normalize to "".
        self._namespace = "" if ns in (":", "") else ns.rstrip(":")

    def get_namespace(self) -> str:
        return self._namespace

    def resolve_target(self, bare: str) -> str:
        return f"{self._namespace}:{bare}" if self._namespace else bare

    def mousePressEvent(self, event):
        # View mode: re-clicking the button that's already the sole selection
        # doesn't change the selection, so Qt won't emit selectionChanged and
        # the normal path won't run. Detect that case and re-fire the view-mode
        # action so the targets get re-selected in Maya and the script re-runs.
        if (
            not self.edit_mode
            and event.button() == Qt.LeftButton
            and not (event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier))
        ):
            item = self._button_at(event.scenePos())
            selected = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
            if item is not None and selected == [item]:
                super().mousePressEvent(event)  # keeps it selected (no change)
                self._apply_view_mode_selection([item])
                return
        # Edit mode: pressing on a button may start a move — open an undo
        # snapshot so the whole drag collapses to one step (committed on release
        # only if something actually moved).
        if (
            self.edit_mode
            and event.button() == Qt.LeftButton
            and self._button_at(event.scenePos()) is not None
        ):
            self.begin_interaction()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and self.edit_mode:
            self.end_interaction()
            # A group move doesn't change the selection, so refresh the box to
            # follow the moved buttons.
            if self._selection_box is not None:
                items = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
                if len(items) >= 2:
                    self._selection_box.set_targets(items)

    def _button_at(self, scene_pos):
        for item in self.items(scene_pos):
            if isinstance(item, ButtonItem):
                return item
        return None

    def delete_selected(self) -> int:
        """Remove the selected buttons from the scene and the doc. Returns the
        number deleted (edit-mode authoring op; view mode is read-only)."""
        items = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
        if not items:
            return 0
        self.push_undo()
        for it in items:
            if it.button in self._doc.buttons:
                self._doc.buttons.remove(it.button)
            self.removeItem(it)
        return len(items)

    def duplicate_selected(self, offset=(GRID_SIZE, GRID_SIZE)) -> list:
        """Duplicate the selected buttons (offset by one grid cell so the
        copies are visible and stay grid-aligned), append them to the doc, and
        select the copies. Returns the new ButtonItems."""
        items = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
        if not items:
            return []
        self.push_undo()
        new_items = []
        for it in items:
            # Round-trip through the dict form so every field is deep-copied.
            btn = schema_mod.Button.from_dict(it.button.to_dict())
            btn.id = self._next_copy_id(btn.id)
            btn.position = (btn.position[0] + offset[0], btn.position[1] + offset[1])
            # Start the copy with no targets so it points at nothing stale:
            # the usual workflow is to duplicate, select a new control, then
            # reassign. This also keeps the label "Get" (which is target-first)
            # reading the fresh Maya selection instead of the original's target.
            btn.targets = []
            self._doc.buttons.append(btn)
            new_items.append(self._add_button_item(btn))
        self.clearSelection()
        for item in new_items:
            item.setSelected(True)
        return new_items

    def _next_copy_id(self, base: str) -> str:
        used = {b.id for b in self._doc.buttons}
        candidate = f"{base}_copy"
        i = 1
        while candidate in used:
            candidate = f"{base}_copy{i}"
            i += 1
        return candidate

    def _schedule_selection_update(self):
        if self._update_pending:
            return
        self._update_pending = True
        QtCore.QTimer.singleShot(0, self._flush_selection_update)

    def _flush_selection_update(self):
        self._update_pending = False
        items = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
        if not self.edit_mode:
            self._apply_view_mode_selection(items)
        self._update_selection_gizmo()
        self.selection_changed.emit(items)

    def selected_button_count(self) -> int:
        return sum(1 for it in self.selectedItems() if isinstance(it, ButtonItem))

    def _update_selection_gizmo(self):
        """Show the group-scale box when 2+ buttons are selected in edit mode;
        otherwise remove it. Refreshes each selected button's own handles so
        they hide under the box and reappear when the selection drops to one."""
        items = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
        if self.edit_mode and len(items) >= 2:
            if self._selection_box is None:
                self._selection_box = SelectionBox()
                self.addItem(self._selection_box)
            self._selection_box.set_targets(items)
        elif self._selection_box is not None:
            self.removeItem(self._selection_box)
            self._selection_box = None
        for it in items:
            it._update_handle_visibility()

    def _apply_view_mode_selection(self, items):
        if not items:
            # Background click — clear Maya's selection too. Standard
            # picker convention; matches what animators expect.
            try:
                from .. import maya_link

                maya_link.select_nodes([])
            except ImportError:
                pass
            except Exception as exc:
                print(f"[picker] deselect failed: {exc}")
            return
        names = self._resolve_targets(items)
        if names:
            try:
                from .. import maya_link

                # Capture the namespace of whatever is selected in Maya right
                # now, *before* we replace the selection — it's our fallback if
                # the picker's own namespace doesn't resolve the targets.
                pre_ns = maya_link.selection_namespace()
                missing = maya_link.select_nodes(names)
                # None of the targets exist under the current namespace. If the
                # user had a namespaced control selected, they likely just
                # forgot to set the namespace — adopt it from that selection and
                # retry. Also fixes the case where the wrong namespace was set.
                if len(missing) == len(names) and pre_ns and pre_ns != self._namespace:
                    self._adopt_namespace(pre_ns)
                    names = self._resolve_targets(items)
                    maya_link.select_nodes(names)
            except ImportError:
                # Standalone PySide test (no maya.cmds) — nothing to select.
                pass
            except Exception as exc:
                print(f"[picker] select failed: {exc}")
        # Embedded scripts are per-button *activation* commands (e.g. an IK/FK
        # switch). Only run one on a single-button selection: a marquee /
        # multi-select is a bulk "select these controls" gesture, and firing
        # every button's script — some of which re-select in Maya — would
        # clobber the full selection we just made. Runs after the select so the
        # script can read cmds.ls(sl=1); executes in Maya's __main__ namespace.
        if len(items) == 1:
            source = items[0].button.script.strip()
            if source:
                self._run_script(source, items[0].button.id)

    def _resolve_targets(self, items) -> list:
        """Flatten the buttons' bare targets into namespace-resolved node
        names, in click order."""
        return [self.resolve_target(bare) for it in items for bare in it.button.targets]

    def _adopt_namespace(self, ns: str) -> None:
        """Set the picker's namespace from an auto-detected value and notify
        the UI so the toolbar combo follows."""
        self.set_namespace(ns)
        self.namespace_auto_set.emit(self._namespace)

    def _run_script(self, source: str, button_id: str) -> None:
        try:
            import __main__

            exec(source, __main__.__dict__)
        except Exception:
            import traceback

            traceback.print_exc()
            print(f"[picker] script on '{button_id}' raised; see traceback above.")

    def create_button(self, shape_name: str, scene_pos: QtCore.QPointF) -> ButtonItem:
        if shape_name not in SHAPE_CATALOG:
            raise KeyError(f"Unknown shape: {shape_name!r}")
        self.push_undo()
        factory, default_color = SHAPE_CATALOG[shape_name]
        btn = schema_mod.Button(
            id=self._next_id(shape_name),
            position=(scene_pos.x(), scene_pos.y()),
            shape=factory(),
            color=default_color,
        )
        self._doc.buttons.append(btn)
        return self._add_button_item(btn)

    def replace_shape(self, items, shape_name: str) -> int:
        """Replace each button's outline with the named catalog primitive,
        scaled to fit that button's current bounding box (uniform, centered) so
        the button stays put and keeps its size. Rotation and everything else
        are untouched. Returns how many buttons changed."""
        if shape_name not in SHAPE_CATALOG:
            raise KeyError(f"Unknown shape: {shape_name!r}")
        buttons = [it for it in items if isinstance(it, ButtonItem)]
        if not buttons:
            return 0

        self.push_undo()
        factory, _ = SHAPE_CATALOG[shape_name]
        for item in buttons:
            current = item.button.shape
            new_shape = factory()
            if len(current) >= 3:
                min_x, min_y, max_x, max_y = schema_mod.bounding_box(current)
                new_shape = schema_mod.fit_polygon_uniform(
                    new_shape,
                    ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0),
                    max_x - min_x,
                    max_y - min_y,
                )
            item.set_shape(new_shape)
        return len(buttons)

    def apply_edited_shape(self, item: ButtonItem, new_shape) -> None:
        """Commit a CV-edited outline from the shape editor dialog as one
        undo step (mirrors `replace_shape`'s undo handling)."""
        self.push_undo()
        item.set_shape(new_shape)

    def _add_button_item(self, btn: schema_mod.Button) -> ButtonItem:
        item = ButtonItem(btn)
        self.addItem(item)
        item.set_edit_mode(self.edit_mode)
        return item

    def _next_id(self, shape_name: str) -> str:
        used = {b.id for b in self._doc.buttons}
        i = 1
        while f"{shape_name}_{i}" in used:
            i += 1
        return f"{shape_name}_{i}"


class PickerView(QtWidgets.QGraphicsView):
    """Pan with middle mouse (or Alt+middle), zoom with the wheel or by
    dragging Alt+right left/right, right-click to add a button."""

    create_button_requested = QtCore.Signal(str, QtCore.QPointF)

    def __init__(self, scene: PickerScene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHint(QtGui.QPainter.Antialiasing)
        self.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        self.setDragMode(QtWidgets.QGraphicsView.RubberBandDrag)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QtWidgets.QGraphicsView.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.StrongFocus)

        self._pan_origin: Optional[QtCore.QPoint] = None
        self._zoom_origin: Optional[QtCore.QPoint] = None
        self._zoom_last_x: Optional[int] = None

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        factor = 1.15 if delta > 0 else 1.0 / 1.15
        self.scale(factor, factor)

    @staticmethod
    def _event_pos(event):
        return event.position().toPoint() if hasattr(event, "position") else event.pos()

    def _zoom_at(self, screen_pos, factor):
        """Scale by `factor`, keeping `screen_pos` anchored to its scene point."""
        prev_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QtWidgets.QGraphicsView.NoAnchor)
        old_scene = self.mapToScene(screen_pos)
        self.scale(factor, factor)
        new_scene = self.mapToScene(screen_pos)
        delta = new_scene - old_scene
        self.translate(delta.x(), delta.y())
        self.setTransformationAnchor(prev_anchor)

    def mousePressEvent(self, event):
        # Alt+right drag = zoom (drag right to zoom in, left to zoom out).
        if event.button() == Qt.RightButton and (event.modifiers() & Qt.AltModifier):
            pos = self._event_pos(event)
            self._zoom_origin = pos
            self._zoom_last_x = pos.x()
            self.setCursor(Qt.SizeHorCursor)
            event.accept()
            return
        # Middle drag (with or without Ctrl) = pan.
        if event.button() == Qt.MiddleButton:
            self._pan_origin = self._event_pos(event)
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._zoom_origin is not None:
            pos = self._event_pos(event)
            dx = pos.x() - self._zoom_last_x
            self._zoom_last_x = pos.x()
            if dx != 0:
                factor = pow(1.01, dx)
                self._zoom_at(self._zoom_origin, factor)
            event.accept()
            return
        if self._pan_origin is not None:
            pos = self._event_pos(event)
            delta = pos - self._pan_origin
            self._pan_origin = pos
            h = self.horizontalScrollBar()
            v = self.verticalScrollBar()
            h.setValue(h.value() - delta.x())
            v.setValue(v.value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.RightButton and self._zoom_origin is not None:
            self._zoom_origin = None
            self._zoom_last_x = None
            self.unsetCursor()
            event.accept()
            return
        if event.button() == Qt.MiddleButton:
            self._pan_origin = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        # Maya-style framing: bare A frames everything, bare F frames the
        # selection. Only bare presses (no modifiers) so they don't clash with
        # the menu shortcuts (Z / Shift+Z / Ctrl+D / Delete).
        mods = event.modifiers()
        no_mod = not (
            mods & (Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier | Qt.MetaModifier)
        )
        if no_mod and event.key() == Qt.Key_A:
            self.frame_all()
            event.accept()
            return
        if no_mod and event.key() == Qt.Key_F:
            self.frame_selected()
            event.accept()
            return
        super().keyPressEvent(event)

    def _frame_rect(self, rect):
        if rect is None or rect.isEmpty():
            return
        margin = 60
        self.fitInView(rect.adjusted(-margin, -margin, margin, margin), Qt.KeepAspectRatio)

    def frame_all(self):
        """Zoom/pan so every button fits in the viewport (the `A` key)."""
        scene = self.scene()
        if scene is None:
            return
        self._frame_rect(scene.itemsBoundingRect())

    def frame_selected(self):
        """Frame the selected buttons; falls back to framing all if the
        selection is empty (the `F` key)."""
        scene = self.scene()
        if scene is None:
            return
        items = [it for it in scene.selectedItems() if isinstance(it, ButtonItem)]
        if not items:
            self.frame_all()
            return
        rect = items[0].sceneBoundingRect()
        for item in items[1:]:
            rect = rect.united(item.sceneBoundingRect())
        self._frame_rect(rect)

    def contextMenuEvent(self, event):
        # Suppress the add-button menu when Alt is held — Alt+RMB is the
        # zoom drag, not a request for the context menu.
        if event.modifiers() & Qt.AltModifier:
            return
        scene = self.scene()
        if not isinstance(scene, PickerScene) or not scene.edit_mode:
            # View mode: no authoring menu. Fall through so any future
            # animator-facing menu (e.g. "select all in group") can live here.
            super().contextMenuEvent(event)
            return
        scene_pos = self.mapToScene(event.pos())
        menu = QtWidgets.QMenu(self)
        add_menu = menu.addMenu("Add button")
        for shape_name in sorted(SHAPE_CATALOG.keys()):
            act = add_menu.addAction(shape_name.capitalize())
            act.triggered.connect(
                lambda _checked=False, s=shape_name: self.create_button_requested.emit(s, scene_pos)
            )

        # Over a button: offer to swap its outline for a catalog shape. Acts on
        # the whole selection when the clicked button is part of it, otherwise
        # on just the clicked one (right-clicking an unselected button).
        clicked = self._button_at(scene_pos)
        if clicked is not None:
            selected = [it for it in scene.selectedItems() if isinstance(it, ButtonItem)]
            targets = selected if clicked in selected else [clicked]
            menu.addSeparator()
            replace_menu = menu.addMenu("Replace shape")
            for shape_name in sorted(SHAPE_CATALOG.keys()):
                act = replace_menu.addAction(shape_name.capitalize())
                act.triggered.connect(
                    lambda _checked=False, s=shape_name, ts=list(targets): scene.replace_shape(ts, s)
                )

            # CV editing only makes sense for one button at a time.
            if len(targets) == 1:
                act_edit_shape = menu.addAction("Edit Shape…")
                act_edit_shape.triggered.connect(
                    lambda _checked=False, t=targets[0]: self._edit_shape(t)
                )

        # exec_() works on both PySide2 and PySide6; PySide2 doesn't expose exec().
        menu.exec_(event.globalPos())

    def _button_at(self, scene_pos) -> Optional[ButtonItem]:
        """The topmost ButtonItem under `scene_pos`, or None. A resize handle
        (a child of the button) resolves to its parent button."""
        for it in self.scene().items(scene_pos):
            candidate = it if isinstance(it, ButtonItem) else it.parentItem()
            if isinstance(candidate, ButtonItem):
                return candidate
        return None

    def _edit_shape(self, item: ButtonItem) -> None:
        """Open the CV editor for `item`; apply the result as one undo step
        if the user clicks Apply, discard it otherwise."""
        dialog = ShapeEditDialog(list(item.button.shape), item.button.color, parent=self)
        if dialog.exec_() == QtWidgets.QDialog.Accepted:
            self.scene().apply_edited_shape(item, dialog.result_shape())
