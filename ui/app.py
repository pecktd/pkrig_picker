"""Main window — File menu, namespace toolbar, canvas + property panel."""
from pathlib import Path
from typing import List, Optional

from .. import schema as schema_mod
from .button_item import ButtonItem
from .canvas import PickerScene, PickerView
from .property_panel import PropertyPanel
from .qt import QtCore, QtGui, QtWidgets, Qt


_NO_NS_LABEL = ":"  # what we show in the combo for "no namespace"

# Hard-coded for the standalone pkrig_picker install (the import path is
# `pkrig_picker.*` but the user-facing brand is just "pkrig").
_HOST_PACKAGE = "pkrig"


class PickerWindow(QtWidgets.QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{_HOST_PACKAGE} — picker")
        self.resize(1280, 800)

        self.scene = PickerScene()
        self.view = PickerView(self.scene)
        self.panel = PropertyPanel(self.scene)

        self.panel.setMinimumWidth(320)

        splitter = QtWidgets.QSplitter(Qt.Horizontal)
        splitter.addWidget(self.view)
        splitter.addWidget(self.panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([800, 380])
        self.setCentralWidget(splitter)

        self.setStyleSheet("QMainWindow { background-color: #2b2b2b; } QLabel { color: #ddd; }")

        self.view.create_button_requested.connect(self.scene.create_button)
        self.scene.selection_changed.connect(self._on_selection_changed)
        self.scene.button_moved.connect(self._on_button_moved)

        self._current_path: Optional[Path] = None
        self._build_menu()
        self._build_namespace_toolbar()
        self._refresh_namespaces()

        # Panel only shows in edit mode; the app opens in view mode.
        self.panel.setVisible(self.scene.edit_mode)

    # --- Menu -------------------------------------------------------------

    def _build_menu(self):
        menu_file = self.menuBar().addMenu("&File")

        act_new = QtGui.QAction("&New", self)
        act_new.triggered.connect(self._on_new)
        menu_file.addAction(act_new)

        act_open = QtGui.QAction("&Open...", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self._on_open)
        menu_file.addAction(act_open)

        act_save = QtGui.QAction("&Save", self)
        act_save.setShortcut("Ctrl+S")
        act_save.triggered.connect(self._on_save)
        menu_file.addAction(act_save)

        act_save_as = QtGui.QAction("Save &As...", self)
        act_save_as.setShortcut("Ctrl+Shift+S")
        act_save_as.triggered.connect(self._on_save_as)
        menu_file.addAction(act_save_as)

        menu_file.addSeparator()

        act_close = QtGui.QAction("E&xit", self)
        act_close.triggered.connect(self.close)
        menu_file.addAction(act_close)

        menu_scene = self.menuBar().addMenu("&Scene")
        act_push = QtGui.QAction("&Push to Maya scene", self)
        act_push.setToolTip(
            "Create polygon meshes in the current Maya scene from the picker buttons. "
            "Replaces any existing 'picker_canvas' group."
        )
        act_push.triggered.connect(self._on_push_to_scene)
        menu_scene.addAction(act_push)

        act_pull = QtGui.QAction("Pu&ll from Maya scene", self)
        act_pull.setToolTip(
            "Replace the picker contents with buttons read from polygon meshes "
            "under 'picker_canvas' in the scene, then delete the group and its "
            "picker-owned shaders. (Undo will restore them.)"
        )
        act_pull.triggered.connect(self._on_pull_from_scene)
        menu_scene.addAction(act_pull)

        menu_mode = self.menuBar().addMenu("&Mode")
        self.act_edit_mode = QtGui.QAction("&Edit Mode", self)
        self.act_edit_mode.setCheckable(True)
        self.act_edit_mode.setChecked(self.scene.edit_mode)
        self.act_edit_mode.setShortcut("Ctrl+E")
        self.act_edit_mode.setToolTip(
            "When on, buttons can be moved/scaled and right-click adds new ones. "
            "When off, the picker is read-only (for animators)."
        )
        self.act_edit_mode.toggled.connect(self._on_edit_mode_toggled)
        menu_mode.addAction(self.act_edit_mode)

    # --- Namespace toolbar ------------------------------------------------

    def _build_namespace_toolbar(self):
        tb = QtWidgets.QToolBar("Namespace", self)
        tb.setMovable(False)
        tb.setFloatable(False)
        self.addToolBar(tb)

        tb.addWidget(QtWidgets.QLabel(" Namespace: "))

        self.ns_combo = QtWidgets.QComboBox()
        self.ns_combo.setEditable(True)
        self.ns_combo.setMinimumWidth(180)
        self.ns_combo.setToolTip(
            "Namespace prefix applied to button targets before selecting them in Maya. "
            "Use \":\" for no namespace."
        )
        self.ns_combo.currentTextChanged.connect(self._on_namespace_changed)
        tb.addWidget(self.ns_combo)

        act_refresh = QtGui.QAction("Refresh", self)
        act_refresh.setToolTip("Re-scan the current scene's namespaces.")
        act_refresh.triggered.connect(self._refresh_namespaces)
        tb.addAction(act_refresh)

        act_from_sel = QtGui.QAction("From selection", self)
        act_from_sel.setToolTip("Pick the namespace of the first currently-selected Maya node.")
        act_from_sel.triggered.connect(self._namespace_from_selection)
        tb.addAction(act_from_sel)

    def _refresh_namespaces(self):
        names = [_NO_NS_LABEL]
        try:
            from .. import maya_link
            names += [n for n in maya_link.list_namespaces() if n != _NO_NS_LABEL]
        except ImportError:
            pass
        except Exception as exc:
            print(f"[picker] namespace list failed: {exc}")

        prev = self.ns_combo.currentText() or _NO_NS_LABEL
        self.ns_combo.blockSignals(True)
        try:
            self.ns_combo.clear()
            self.ns_combo.addItems(names)
        finally:
            self.ns_combo.blockSignals(False)
        # Preserve current selection if still valid.
        if prev in names:
            self.ns_combo.setCurrentText(prev)
        else:
            self.ns_combo.setCurrentText(_NO_NS_LABEL)

    def _namespace_from_selection(self):
        try:
            from .. import maya_link
            ns = maya_link.selection_namespace()
        except ImportError:
            self.statusBar().showMessage("Maya is not available", 2000)
            return
        except Exception as exc:
            self.statusBar().showMessage(f"From-selection failed: {exc}", 3000)
            return
        # Make sure the combo can show it even if it's not in the list yet.
        target = ns if ns else _NO_NS_LABEL
        if self.ns_combo.findText(target) < 0:
            self.ns_combo.addItem(target)
        self.ns_combo.setCurrentText(target)

    def _on_namespace_changed(self, text: str):
        self.scene.set_namespace(text)

    # --- File-menu slots --------------------------------------------------

    def _on_new(self):
        self.scene.set_doc(schema_mod.PickerDoc())
        self._current_path = None
        self._update_title()

    def _on_open(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open picker", "", "JSON (*.json)")
        if not path:
            return
        doc = schema_mod.load(path)
        self.scene.set_doc(doc)
        self._current_path = Path(path)
        self._update_title()

    def _on_save(self):
        if self._current_path is None:
            self._on_save_as()
            return
        schema_mod.save(self._current_path, self.scene.get_doc())

    def _on_save_as(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save picker as", "", "JSON (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        schema_mod.save(path, self.scene.get_doc())
        self._current_path = Path(path)
        self._update_title()

    def _update_title(self):
        suffix = "" if self._current_path is None else f" — {self._current_path.name}"
        self.setWindowTitle(f"{_HOST_PACKAGE} — picker{suffix}")

    # --- Other slots ------------------------------------------------------

    def _on_edit_mode_toggled(self, on: bool):
        self.scene.set_edit_mode(on)
        self.panel.setVisible(on)
        self.statusBar().showMessage("Edit mode" if on else "View mode", 2000)

    def _on_push_to_scene(self):
        doc = self.scene.get_doc()
        if not doc.buttons:
            self.statusBar().showMessage("Nothing to push — the picker is empty.", 3000)
            return
        try:
            from .. import scene_io
            group = scene_io.push_to_scene(doc)
        except ImportError:
            self.statusBar().showMessage("Maya is not available.", 3000)
            return
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self.statusBar().showMessage(f"Push failed: {exc}", 5000)
            return
        self.statusBar().showMessage(
            f"Pushed {len(doc.buttons)} button(s) to '{group}'.", 5000
        )

    def _on_pull_from_scene(self):
        try:
            from .. import scene_io
            doc = scene_io.pull_from_scene()
        except ImportError:
            self.statusBar().showMessage("Maya is not available.", 3000)
            return
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self.statusBar().showMessage(f"Pull failed: {exc}", 5000)
            return
        self.scene.set_doc(doc)
        self.statusBar().showMessage(
            f"Pulled {len(doc.buttons)} button(s) from scene.", 5000
        )

    def _on_selection_changed(self, items: List[ButtonItem]):
        if not items:
            self.panel.set_button(None, None)
            return
        # Picking the last works the same as node_graph; selectedItems() is
        # in unspecified order but stable enough for "show one in the panel".
        last = items[-1]
        self.panel.set_button(last.button, last)

    def _on_button_moved(self, item: ButtonItem):
        self.panel.refresh_position(item.button)
