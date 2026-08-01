"""Main window — File menu, namespace toolbar, tabbed canvas + property panel.

Each open picker file lives in its own ``_DocumentTab`` (scene + canvas view +
property panel + file path); the window stacks them in a QTabWidget so several
pickers are open at once. Namespace, edit/view mode and snap are per-tab — the
menu and toolbar always drive, and reflect, the active tab.
"""

from pathlib import Path
from typing import List, Optional

from .. import schema as schema_mod
from .button_item import ButtonItem
from .canvas import PickerScene, PickerView
from .property_panel import PropertyPanel
from .qt import QtCore, QtGui, QtWidgets, Qt
from .shape_edit_dialog import ShapeEditDialog


_NO_NS_LABEL = ":"  # what we show in the combo for "no namespace"

# Derived from the top-level package this module is imported under (e.g.
# "megarig_maya" here, "pkrig4" if you drop the picker folder into pkrig4).
# Keeps the window title aligned with the host project without any edits
# after a copy/paste port.
_HOST_PACKAGE = (__package__ or "").split(".", 1)[0] or "picker"


class _DocumentTab(QtWidgets.QWidget):
    """One open picker file: its own scene, canvas view, property panel and
    file path. The window stacks these in a QTabWidget so several pickers are
    open at once, each with independent namespace, edit/view mode and snap."""

    def __init__(self, doc=None, path=None, parent=None):
        super().__init__(parent)
        self.scene = PickerScene()
        self.view = PickerView(self.scene)
        self.panel = PropertyPanel(self.scene)
        self.panel.setMinimumWidth(320)
        self.current_path: Optional[Path] = Path(path) if path else None

        splitter = QtWidgets.QSplitter(Qt.Horizontal)
        splitter.addWidget(self.view)
        splitter.addWidget(self.panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([800, 380])

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        self.view.create_button_requested.connect(self.scene.create_button)
        self.scene.selection_changed.connect(self._on_selection_changed)

        if doc is not None:
            self.scene.set_doc(doc)
        # Panel only shows in edit mode; a tab opens in view mode.
        self.panel.setVisible(self.scene.edit_mode)

    def title(self) -> str:
        # `.stem` drops the .picker extension — the tab tooltip still carries
        # the full path.
        base = self.current_path.stem if self.current_path else "Untitled"
        ns = self.scene.get_namespace()
        # Show the namespace so two tabs of the same file (same character, two
        # instances) are told apart at a glance.
        return f"{base}  [{ns}]" if ns else base

    def set_edit_mode(self, on: bool) -> None:
        self.scene.set_edit_mode(on)
        self.panel.setVisible(on)

    def _on_selection_changed(self, items: List[ButtonItem]):
        if not items:
            self.panel.set_button(None, None)
            return
        # Picking the last works the same as node_graph; selectedItems() is in
        # unspecified order but stable enough for "show one in the panel".
        last = items[-1]
        self.panel.set_button(last.button, last)


class PickerWindow(QtWidgets.QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Stable object name so the Maya launcher can find and delete this
        # window's leftover workspaceControl before re-docking a fresh one.
        self.setObjectName(f"{_HOST_PACKAGE}_PickerWindow")
        self.setWindowTitle(f"{_HOST_PACKAGE} — picker")
        self.resize(1280, 800)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self._on_tab_close_requested)
        self.setCentralWidget(self.tabs)

        self.setStyleSheet("QMainWindow { background-color: #2b2b2b; } QLabel { color: #ddd; }")

        self._build_menu()
        self._build_namespace_toolbar()
        self._refresh_namespaces()

        # Open with one empty document so the window is never blank.
        self._add_tab(schema_mod.PickerDoc(), None)

    # --- Tabs -------------------------------------------------------------

    @property
    def current(self) -> Optional["_DocumentTab"]:
        """The active document tab, or None when (transiently) there are none."""
        w = self.tabs.currentWidget()
        return w if isinstance(w, _DocumentTab) else None

    def _add_tab(self, doc, path) -> "_DocumentTab":
        tab = _DocumentTab(doc=doc, path=path)
        tab.scene.namespace_auto_set.connect(self._on_namespace_auto_set)
        # The authoring shortcuts are scoped to whichever canvas has focus, so
        # register them on every tab's view (see _build_menu for the context).
        for act in (self.act_undo, self.act_redo, self.act_duplicate, self.act_delete, self.act_edit_shape):
            tab.view.addAction(act)
        idx = self.tabs.addTab(tab, tab.title())
        self.tabs.setTabToolTip(idx, str(path) if path else "")
        self.tabs.setCurrentIndex(idx)  # fires _on_tab_changed -> sync chrome
        return tab

    def _tab_for_path(self, path: Path) -> Optional["_DocumentTab"]:
        """The open tab already showing `path`, or None. Resolved so "./a.picker"
        and its absolute form match."""
        try:
            target = path.resolve()
        except OSError:
            target = path
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if not isinstance(w, _DocumentTab) or w.current_path is None:
                continue
            try:
                same = w.current_path.resolve() == target
            except OSError:
                same = w.current_path == path
            if same:
                return w
        return None

    def _on_tab_changed(self, index: int) -> None:
        self._sync_chrome_to_current()

    def _sync_chrome_to_current(self) -> None:
        """Point the menu/toolbar at the active tab: namespace combo, edit-mode
        and snap checks, authoring-action enablement, and the window title."""
        tab = self.current
        if tab is None:
            return
        scene = tab.scene

        text = scene.get_namespace() or _NO_NS_LABEL
        self.ns_combo.blockSignals(True)
        try:
            if self.ns_combo.findText(text) < 0:
                self.ns_combo.addItem(text)
            self.ns_combo.setCurrentText(text)
        finally:
            self.ns_combo.blockSignals(False)

        self.act_edit_mode.blockSignals(True)
        self.act_edit_mode.setChecked(scene.edit_mode)
        self.act_edit_mode.blockSignals(False)

        self.act_snap.blockSignals(True)
        self.act_snap.setChecked(scene.snap_to_grid)
        self.act_snap.blockSignals(False)

        for act in (self.act_undo, self.act_redo, self.act_duplicate, self.act_delete, self.act_edit_shape):
            act.setEnabled(scene.edit_mode)

        self._update_title()

    def _on_tab_close_requested(self, index: int) -> None:
        w = self.tabs.widget(index)
        self.tabs.removeTab(index)
        if w is not None:
            w.deleteLater()
        # Never leave the window with zero tabs.
        if self.tabs.count() == 0:
            self._add_tab(schema_mod.PickerDoc(), None)

    def _update_tab_label(self, tab: "_DocumentTab") -> None:
        idx = self.tabs.indexOf(tab)
        if idx >= 0:
            self.tabs.setTabText(idx, tab.title())
            self.tabs.setTabToolTip(idx, str(tab.current_path) if tab.current_path else "")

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

        menu_edit = self.menuBar().addMenu("&Edit")

        # Maya-style undo hotkeys: Z undo, Shift+Z redo.
        self.act_undo = QtGui.QAction("&Undo", self)
        self.act_undo.setShortcut(QtGui.QKeySequence("Z"))
        self.act_undo.setToolTip("Undo the last change. (Edit mode only.)")
        self.act_undo.triggered.connect(self._on_undo)
        menu_edit.addAction(self.act_undo)

        self.act_redo = QtGui.QAction("&Redo", self)
        self.act_redo.setShortcut(QtGui.QKeySequence("Shift+Z"))
        self.act_redo.setToolTip("Redo the last undone change. (Edit mode only.)")
        self.act_redo.triggered.connect(self._on_redo)
        menu_edit.addAction(self.act_redo)

        menu_edit.addSeparator()

        self.act_duplicate = QtGui.QAction("&Duplicate", self)
        self.act_duplicate.setShortcut("Ctrl+D")
        self.act_duplicate.setToolTip("Duplicate the selected button(s). (Edit mode only.)")
        self.act_duplicate.triggered.connect(self._on_duplicate)
        menu_edit.addAction(self.act_duplicate)

        self.act_delete = QtGui.QAction("De&lete", self)
        self.act_delete.setShortcuts([QtGui.QKeySequence.Delete, QtGui.QKeySequence("Backspace")])
        self.act_delete.setToolTip("Delete the selected button(s). (Edit mode only.)")
        self.act_delete.triggered.connect(self._on_delete)
        menu_edit.addAction(self.act_delete)

        self.act_edit_shape = QtGui.QAction("Edit Selected &Shape...", self)
        self.act_edit_shape.setToolTip(
            "Edit the selected button's CVs. (Edit mode only, exactly one button selected.)"
        )
        self.act_edit_shape.triggered.connect(self._on_edit_shape)
        menu_edit.addAction(self.act_edit_shape)

        # Scope the shortcuts to the canvas view so Z / Shift+Z / Ctrl+D / Delete
        # fire only when the canvas has focus — never while typing in the
        # property panel (a bare "z" would otherwise be swallowed). Each tab's
        # view registers these actions in _add_tab; they start disabled (view
        # mode) and _sync_chrome_to_current enables them per active tab.
        for act in (self.act_undo, self.act_redo, self.act_duplicate, self.act_delete, self.act_edit_shape):
            act.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            act.setEnabled(False)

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
        self.act_edit_mode.setChecked(False)  # synced to the active tab
        self.act_edit_mode.setShortcut("Ctrl+E")
        self.act_edit_mode.setToolTip(
            "When on, buttons can be moved/scaled and right-click adds new ones. "
            "When off, the picker is read-only (for animators)."
        )
        self.act_edit_mode.toggled.connect(self._on_edit_mode_toggled)
        menu_mode.addAction(self.act_edit_mode)

        self.act_snap = QtGui.QAction("Snap to &Grid", self)
        self.act_snap.setCheckable(True)
        self.act_snap.setChecked(True)  # synced to the active tab
        self.act_snap.setToolTip(
            "Snap button positions to the grid while dragging in edit mode. "
            "The grid is only shown in edit mode."
        )
        self.act_snap.toggled.connect(self._on_snap_toggled)
        menu_mode.addAction(self.act_snap)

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
            'Use ":" for no namespace.'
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
        tab = self.current
        if tab is not None:
            tab.scene.set_namespace(text)
            self._update_tab_label(tab)

    def _on_namespace_auto_set(self, ns: str):
        """A scene adopted a namespace from the Maya selection (targets didn't
        resolve). Reflect it in the combo without re-triggering set_namespace —
        the scene already applied it. Ignore a background tab so it can't hijack
        the combo the active tab is showing."""
        tab = self.current
        if tab is None or self.sender() is not tab.scene:
            return
        target = ns if ns else _NO_NS_LABEL
        self.ns_combo.blockSignals(True)
        try:
            if self.ns_combo.findText(target) < 0:
                self.ns_combo.addItem(target)
            self.ns_combo.setCurrentText(target)
        finally:
            self.ns_combo.blockSignals(False)
        self._update_tab_label(tab)
        self.statusBar().showMessage(f"Namespace set to '{target}' from selection.", 3000)

    # --- File-menu slots --------------------------------------------------

    def _on_new(self):
        # Each New is its own tab, so it never discards an open picker.
        self._add_tab(schema_mod.PickerDoc(), None)

    def _on_open(self):
        # Accept legacy .json too so older picker files still open.
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open picker", "", "Picker (*.picker *.json)"
        )
        if not path:
            return
        # Re-opening a file already open just focuses its tab (no duplicate).
        existing = self._tab_for_path(Path(path))
        if existing is not None:
            self.tabs.setCurrentWidget(existing)
            return
        doc = schema_mod.load(path)
        self._add_tab(doc, path)

    def _on_save(self):
        tab = self.current
        if tab is None:
            return
        if tab.current_path is None:
            self._on_save_as()
            return
        schema_mod.save(tab.current_path, tab.scene.get_doc())
        self.statusBar().showMessage(f"Saved {tab.current_path.name}", 2000)

    def _on_save_as(self):
        tab = self.current
        if tab is None:
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save picker as", "", "Picker (*.picker)"
        )
        if not path:
            return
        if not path.lower().endswith(".picker"):
            path += ".picker"
        schema_mod.save(path, tab.scene.get_doc())
        tab.current_path = Path(path)
        self._update_tab_label(tab)
        self._update_title()

    def _update_title(self):
        tab = self.current
        suffix = "" if tab is None or tab.current_path is None else f" — {tab.current_path.name}"
        self.setWindowTitle(f"{_HOST_PACKAGE} — picker{suffix}")

    # --- Other slots ------------------------------------------------------

    def _on_edit_mode_toggled(self, on: bool):
        tab = self.current
        if tab is None:
            return
        tab.set_edit_mode(on)
        # Undo/redo/duplicate/delete/edit-shape are edit-mode authoring ops.
        for act in (self.act_undo, self.act_redo, self.act_duplicate, self.act_delete, self.act_edit_shape):
            act.setEnabled(on)
        self.statusBar().showMessage("Edit mode" if on else "View mode", 2000)

    def _on_undo(self):
        tab = self.current
        if tab is not None and tab.scene.undo():
            tab.panel.set_button(None, None)  # the shown button may be gone
            self.statusBar().showMessage("Undo", 1500)
        else:
            self.statusBar().showMessage("Nothing to undo", 1500)

    def _on_redo(self):
        tab = self.current
        if tab is not None and tab.scene.redo():
            tab.panel.set_button(None, None)
            self.statusBar().showMessage("Redo", 1500)
        else:
            self.statusBar().showMessage("Nothing to redo", 1500)

    def _on_duplicate(self):
        tab = self.current
        if tab is None:
            return
        new_items = tab.scene.duplicate_selected()
        if new_items:
            self.statusBar().showMessage(f"Duplicated {len(new_items)} button(s).", 2000)

    def _on_delete(self):
        tab = self.current
        if tab is None:
            return
        count = tab.scene.delete_selected()
        if count:
            self.statusBar().showMessage(f"Deleted {count} button(s).", 2000)

    def _on_edit_shape(self):
        tab = self.current
        if tab is None:
            return
        items = [it for it in tab.scene.selectedItems() if isinstance(it, ButtonItem)]
        if len(items) != 1:
            self.statusBar().showMessage("Select exactly one button to edit its shape.", 2000)
            return
        item = items[0]
        dialog = ShapeEditDialog(list(item.button.shape), item.button.color, parent=self)
        if dialog.exec_() == QtWidgets.QDialog.Accepted:
            tab.scene.apply_edited_shape(item, dialog.result_shape())
            self.statusBar().showMessage("Shape updated.", 2000)

    def _on_snap_toggled(self, on: bool):
        if self.current is not None:
            self.current.scene.set_snap_to_grid(on)
        self.statusBar().showMessage("Snap to grid on" if on else "Snap to grid off", 2000)

    def _on_push_to_scene(self):
        tab = self.current
        if tab is None:
            return
        doc = tab.scene.get_doc()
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
        self.statusBar().showMessage(f"Pushed {len(doc.buttons)} button(s) to '{group}'.", 5000)

    def _on_pull_from_scene(self):
        tab = self.current
        if tab is None:
            return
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
        tab.scene.set_doc(doc)
        self.statusBar().showMessage(f"Pulled {len(doc.buttons)} button(s) from scene.", 5000)
