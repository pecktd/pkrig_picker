"""PickerCanvas — QGraphicsScene + QGraphicsView.

Pan with middle mouse, zoom with wheel. Right-click opens an "Add button"
submenu of primitive shapes; selecting one creates a button at the
right-click position.
"""
from typing import Callable, Dict, List, Optional, Tuple

from .. import schema as schema_mod
from .button_item import ButtonItem
from .qt import QtCore, QtGui, QtWidgets, Qt


_SCENE_RECT = QtCore.QRectF(-2000, -2000, 4000, 4000)
_BG_COLOR = QtGui.QColor(36, 36, 40)


# Catalog of primitive shapes shown in the right-click menu. Each entry maps
# a label -> (no-arg factory returning a polygon outline, default fill color).
# Extend this dict to add new primitives.
ShapeFactory = Callable[[], List[Tuple[float, float]]]

SHAPE_CATALOG: Dict[str, Tuple[ShapeFactory, str]] = {
    "rectangle": (lambda: schema_mod.rectangle(40.0, 24.0), "#88aacc"),
    "hexagon":   (lambda: schema_mod.hexagon(20.0),         "#cc8866"),
    "octagon":   (lambda: schema_mod.octagon(22.0),         "#88cc88"),
}


class PickerScene(QtWidgets.QGraphicsScene):
    """Holds the current picker document and one ButtonItem per button."""

    # Emits the currently-selected ButtonItem instances (no particular
    # order; subscribers typically take the last for "what to show in the
    # property panel").
    selection_changed = QtCore.Signal(list)
    # Fires after a ButtonItem's scene position has changed (e.g. canvas
    # drag in edit mode). Payload is the ButtonItem itself, typed as
    # `object` to dodge the forward-reference. The property panel listens
    # to keep its X/Y fields in sync while the user drags.
    button_moved = QtCore.Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSceneRect(_SCENE_RECT)
        self.setBackgroundBrush(QtGui.QBrush(_BG_COLOR))
        self._doc: schema_mod.PickerDoc = schema_mod.PickerDoc()
        # Default to view mode so the app opens read-only for animators.
        self.edit_mode: bool = False
        # Namespace prefix applied to button.targets before selecting them
        # in Maya. Empty string means "use bare names" (root namespace).
        self._namespace: str = ""
        # Coalesce rapid selectionChanged fires (e.g. rubber-band) into a
        # single trailing update — otherwise scripts on selected buttons
        # would run once per item added.
        self._update_pending: bool = False
        self.selectionChanged.connect(self._schedule_selection_update)

    def get_doc(self) -> schema_mod.PickerDoc:
        return self._doc

    def set_doc(self, doc: schema_mod.PickerDoc) -> None:
        """Replace the current doc and rebuild the scene's items to match."""
        self.clear()
        self._doc = doc
        for btn in doc.buttons:
            self._add_button_item(btn)

    def set_edit_mode(self, on: bool) -> None:
        self.edit_mode = bool(on)
        for item in self.items():
            if isinstance(item, ButtonItem):
                item.set_edit_mode(self.edit_mode)

    def set_namespace(self, ns: str) -> None:
        ns = (ns or "").strip()
        # ":" is the UI shorthand for "no namespace"; normalize to "".
        self._namespace = "" if ns in (":", "") else ns.rstrip(":")

    def get_namespace(self) -> str:
        return self._namespace

    def resolve_target(self, bare: str) -> str:
        return f"{self._namespace}:{bare}" if self._namespace else bare

    def _schedule_selection_update(self):
        if self._update_pending:
            return
        self._update_pending = True
        QtCore.QTimer.singleShot(0, self._flush_selection_update)

    def _flush_selection_update(self):
        self._update_pending = False
        items = [it for it in self.selectedItems() if isinstance(it, ButtonItem)]
        if not self.edit_mode:
            self.apply_view_mode_action(items)
        self.selection_changed.emit(items)

    def apply_view_mode_action(self, items):
        """Run the view-mode click action (select targets in Maya, run
        scripts) for the given buttons. Normally called from the
        `selectionChanged` flush; also called directly from
        `ButtonItem.mousePressEvent` when a click on the already-selected
        button keeps Qt's selection unchanged (so the signal never fires
        but the user still expects the script to re-run)."""
        self._apply_view_mode_selection(items)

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
        names = []
        for it in items:
            for bare in it.button.targets:
                names.append(self.resolve_target(bare))
        if names:
            try:
                from .. import maya_link
                maya_link.select_nodes(names)
            except ImportError:
                # Standalone PySide test (no maya.cmds) — nothing to select.
                pass
            except Exception as exc:
                print(f"[picker] select failed: {exc}")
        # Run any embedded scripts after the targets are selected so the
        # script can use cmds.ls(sl=1) to see them. Scripts run in Maya's
        # __main__ namespace; user-defined globals and imports are visible.
        for it in items:
            source = it.button.script.strip()
            if source:
                self._run_script(source, it.button.id)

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
        factory, default_color = SHAPE_CATALOG[shape_name]
        btn = schema_mod.Button(
            id=self._next_id(shape_name),
            position=(scene_pos.x(), scene_pos.y()),
            shape=factory(),
            color=default_color,
        )
        self._doc.buttons.append(btn)
        return self._add_button_item(btn)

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
    """Pan with middle mouse, zoom with wheel, right-click to add a button."""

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

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        factor = 1.15 if delta > 0 else 1.0 / 1.15
        self.scale(factor, factor)

    @staticmethod
    def _event_pos(event):
        return event.position().toPoint() if hasattr(event, "position") else event.pos()

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self._pan_origin = self._event_pos(event)
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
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
        if event.button() == Qt.MiddleButton:
            self._pan_origin = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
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
        # exec_() works on both PySide2 and PySide6; PySide2 doesn't expose exec().
        menu.exec_(event.globalPos())
