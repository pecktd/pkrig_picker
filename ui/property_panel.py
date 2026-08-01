"""PropertyPanel — edits the currently-selected button's attrs.

Lives in the right pane of the main window. Edits commit on focus-out.
Pure Qt; no Maya imports.
"""

from typing import Optional

from .. import schema as schema_mod
from . import completion
from .button_item import ButtonItem
from .code_editor import CodeEdit
from .qt import QtCore, QtGui, QtWidgets, Qt


class _MultiLineEdit(QtWidgets.QPlainTextEdit):
    """QPlainTextEdit that emits a Qt-signal when it loses focus, so the
    parent panel can commit the new value at the same moment QLineEdit
    fields commit on `editingFinished`.

    With `zoomable=True`, Ctrl+wheel scales the font (like a code editor)
    instead of scrolling the text."""

    editing_finished = QtCore.Signal()

    def __init__(self, *args, zoomable=False, **kwargs):
        super().__init__(*args, **kwargs)
        self._zoomable = bool(zoomable)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editing_finished.emit()

    def wheelEvent(self, event):
        if self._zoomable and (event.modifiers() & Qt.ControlModifier):
            delta = event.angleDelta().y()
            if delta > 0:
                self.zoomIn(1)
            elif delta < 0:
                self.zoomOut(1)
            event.accept()
            return
        super().wheelEvent(event)


class PropertyPanel(QtWidgets.QWidget):
    def __init__(self, scene, parent=None):
        super().__init__(parent)
        self._scene = scene  # used for id-uniqueness check
        self._button: Optional[schema_mod.Button] = None
        self._item: Optional[ButtonItem] = None
        self._suppress: bool = False  # blocks commits while we're populating

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)

        # Scalar fields stay in a form; Targets/Script go in a splitter below.
        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(form)

        self.id_edit = QtWidgets.QLineEdit()
        self.id_edit.editingFinished.connect(self._commit_id)
        form.addRow("ID", self.id_edit)

        self.label_edit = QtWidgets.QLineEdit()
        self.label_edit.editingFinished.connect(self._commit_label)

        self.label_grab_btn = QtWidgets.QToolButton()
        self.label_grab_btn.setText("Get")
        self.label_grab_btn.setToolTip(
            "Set the label from the node name. Uses the button's first target, "
            "or the current Maya selection if it has none."
        )
        self.label_grab_btn.clicked.connect(self._grab_label)

        label_container = QtWidgets.QWidget()
        label_layout = QtWidgets.QHBoxLayout(label_container)
        label_layout.setContentsMargins(0, 0, 0, 0)
        label_layout.setSpacing(4)
        label_layout.addWidget(self.label_edit, 1)
        label_layout.addWidget(self.label_grab_btn)
        form.addRow("Label", label_container)

        self.color_edit = QtWidgets.QLineEdit()
        self.color_edit.setPlaceholderText("#88ccff")
        self.color_edit.editingFinished.connect(self._commit_color)

        self.color_swatch = QtWidgets.QToolButton()
        self.color_swatch.setFixedSize(22, 22)
        self.color_swatch.setToolTip("Pick color…")
        self.color_swatch.setAutoRaise(False)
        self.color_swatch.clicked.connect(self._pick_color)

        self.color_grab_btn = QtWidgets.QToolButton()
        self.color_grab_btn.setText("Get")
        self.color_grab_btn.setToolTip(
            "Set the color from the selected node's shape override color."
        )
        self.color_grab_btn.clicked.connect(self._grab_color_from_selection)

        color_container = QtWidgets.QWidget()
        color_layout = QtWidgets.QHBoxLayout(color_container)
        color_layout.setContentsMargins(0, 0, 0, 0)
        color_layout.setSpacing(4)
        color_layout.addWidget(self.color_swatch)
        color_layout.addWidget(self.color_edit, 1)
        color_layout.addWidget(self.color_grab_btn)
        form.addRow("Color", color_container)

        self.text_scale_spin = QtWidgets.QDoubleSpinBox()
        self.text_scale_spin.setRange(0.5, 4.0)
        self.text_scale_spin.setSingleStep(0.1)
        self.text_scale_spin.setDecimals(1)
        self.text_scale_spin.setValue(1.0)
        self.text_scale_spin.setToolTip(
            "Multiplier on the auto-computed label font size. 1.0 keeps the default."
        )
        self.text_scale_spin.valueChanged.connect(self._commit_text_scale)
        form.addRow("Text size", self.text_scale_spin)

        # --- Targets section (splitter top) -------------------------------
        self.targets_edit = _MultiLineEdit()
        self.targets_edit.setPlaceholderText(
            "One controller name per line\n(bare names, no namespace)"
        )
        self.targets_edit.editing_finished.connect(self._commit_targets)

        self.grab_btn = QtWidgets.QPushButton("Grab from Maya selection")
        self.grab_btn.setToolTip(
            "Replace the targets list with the bare names of the currently-selected Maya nodes."
        )
        self.grab_btn.clicked.connect(self._grab_targets_from_selection)

        # Visibility link: a node whose visibility drives whether this button is
        # shown in view mode. Empty = always shown. Edit mode ignores it.
        self.vis_edit = QtWidgets.QLineEdit()
        self.vis_edit.setPlaceholderText("(optional) node — hides this button when it's hidden")
        self.vis_edit.setToolTip(
            "Bare node name (namespace-resolved like targets). In view/animator "
            "mode this button is hidden whenever that node is hidden in Maya "
            "(e.g. an IK/FK group). Leave empty to always show. Edit mode always "
            "shows every button. With several buttons selected, editing this "
            "applies to all of them."
        )
        self.vis_edit.editingFinished.connect(self._commit_vis_node)

        self.vis_grab_btn = QtWidgets.QToolButton()
        self.vis_grab_btn.setText("Get")
        self.vis_grab_btn.setToolTip(
            "Set the visibility link from the first selected Maya node. Applies "
            "to every button currently selected in the picker."
        )
        self.vis_grab_btn.clicked.connect(self._grab_vis_from_selection)

        vis_row = QtWidgets.QWidget()
        vis_layout = QtWidgets.QHBoxLayout(vis_row)
        vis_layout.setContentsMargins(0, 0, 0, 0)
        vis_layout.setSpacing(4)
        vis_layout.addWidget(QtWidgets.QLabel("Vis link"))
        vis_layout.addWidget(self.vis_edit, 1)
        vis_layout.addWidget(self.vis_grab_btn)

        targets_group = QtWidgets.QWidget()
        targets_layout = QtWidgets.QVBoxLayout(targets_group)
        targets_layout.setContentsMargins(0, 0, 0, 0)
        targets_layout.setSpacing(4)
        targets_layout.addWidget(QtWidgets.QLabel("Targets"))
        targets_layout.addWidget(self.targets_edit, 1)
        targets_layout.addWidget(self.grab_btn)
        targets_layout.addWidget(vis_row)

        # --- Script section (splitter bottom) -----------------------------
        # CodeEdit brings Python syntax highlighting, Ctrl+wheel font zoom, and
        # autocomplete over maya.cmds + the host package (see completion.py).
        self.script_edit = CodeEdit()
        self.script_edit.setPlaceholderText(
            "Optional Python script run after the targets are selected.\n"
            "Use cmds.ls(sl=1) to see the selection.\n"
            "Ctrl+Space to autocomplete, Ctrl+scroll to zoom the font."
        )
        # ~5 lines tall by default; the splitter still lets the user resize.
        self.script_edit.setMinimumHeight(
            QtGui.QFontMetrics(self.script_edit.font()).lineSpacing() * 5 + 12
        )
        self.script_edit.set_scope_provider(
            lambda: completion.build_scope(self.script_edit.toPlainText())
        )
        self.script_edit.editing_finished.connect(self._commit_script)

        script_group = QtWidgets.QWidget()
        script_layout = QtWidgets.QVBoxLayout(script_group)
        script_layout.setContentsMargins(0, 0, 0, 0)
        script_layout.setSpacing(4)
        script_layout.addWidget(QtWidgets.QLabel("Script"))
        script_layout.addWidget(self.script_edit, 1)

        # Draggable divider between Targets and Script.
        edit_splitter = QtWidgets.QSplitter(Qt.Vertical)
        edit_splitter.addWidget(targets_group)
        edit_splitter.addWidget(script_group)
        edit_splitter.setStretchFactor(0, 1)
        edit_splitter.setStretchFactor(1, 1)
        edit_splitter.setChildrenCollapsible(False)
        outer.addWidget(edit_splitter, 1)

        self.set_button(None, None)

    def set_button(
        self,
        button: Optional[schema_mod.Button],
        item: Optional[ButtonItem],
    ) -> None:
        self._suppress = True
        try:
            self._button = button
            self._item = item
            enabled = button is not None
            self.setEnabled(enabled)
            if button is None:
                self.id_edit.clear()
                self.label_edit.clear()
                self.color_edit.clear()
                self._update_swatch("")
                self.text_scale_spin.setValue(1.0)
                self.targets_edit.clear()
                self.vis_edit.clear()
                self.script_edit.clear()
                return
            self.id_edit.setText(button.id)
            self.label_edit.setText(button.label)
            self.color_edit.setText(button.color)
            self._update_swatch(button.color)
            self.text_scale_spin.setValue(button.text_scale)
            self.targets_edit.setPlainText("\n".join(button.targets))
            self.vis_edit.setText(button.vis_node)
            self.script_edit.setPlainText(button.script)
        finally:
            self._suppress = False

    def _commit_id(self):
        if self._suppress or self._button is None:
            return
        new_id = self.id_edit.text().strip()
        if not new_id or new_id == self._button.id:
            self.id_edit.setText(self._button.id)
            return
        existing = {b.id for b in self._scene.get_doc().buttons if b is not self._button}
        if new_id in existing:
            # Duplicate ID; revert silently.
            self.id_edit.setText(self._button.id)
            return
        self._scene.push_undo()
        self._button.id = new_id

    def _commit_label(self):
        if self._suppress or self._button is None:
            return
        new = self.label_edit.text()
        if new == self._button.label:
            return
        self._scene.push_undo()
        self._button.label = new
        if self._item is not None:
            self._item.update()

    def _grab_label(self):
        if self._button is None:
            return
        source = self._label_source_name()
        if not source:
            print("[picker] label Get: no target on the button and nothing selected in Maya.")
            return
        # Use the node name directly as the label (this snapshot has no
        # naming-convention parser to extract a "middle" part).
        self.label_edit.setText(source)
        self._commit_label()

    def _label_source_name(self) -> str:
        """Node name to derive the label from: the button's first target if it
        has one, else the first currently-selected Maya node (bare name)."""
        if self._button.targets:
            return self._button.targets[0]
        try:
            from .. import maya_link

            names = maya_link.selection_bare_names()
        except ImportError:
            # Standalone PySide test — no Maya selection to read.
            return ""
        except Exception as exc:
            print(f"[picker] grab-label failed: {exc}")
            return ""
        return names[0] if names else ""

    def _commit_color(self):
        if self._suppress or self._button is None:
            return
        new = self.color_edit.text().strip()
        if new == self._button.color:
            return
        self._scene.push_undo()
        self._button.color = new
        self._update_swatch(self._button.color)
        if self._item is not None:
            self._item.update()

    def _pick_color(self):
        if self._button is None:
            return
        initial = QtGui.QColor(self._button.color) if self._button.color else QtGui.QColor()
        if not initial.isValid():
            initial = QtGui.QColor("#88ccff")
        chosen = QtWidgets.QColorDialog.getColor(initial, self, "Pick button color")
        if not chosen.isValid():
            return
        hex_str = chosen.name()  # "#rrggbb"
        self.color_edit.setText(hex_str)
        self._commit_color()

    def _grab_color_from_selection(self):
        if self._button is None:
            return
        try:
            from .. import maya_link

            hex_str = maya_link.selection_override_color()
        except ImportError:
            # Standalone PySide test — no Maya selection to read.
            return
        except Exception as exc:
            print(f"[picker] grab-color failed: {exc}")
            return
        if not hex_str:
            return
        self.color_edit.setText(hex_str)
        self._commit_color()

    def _update_swatch(self, color_str: str):
        qc = QtGui.QColor(color_str) if color_str else QtGui.QColor()
        if qc.isValid():
            self.color_swatch.setStyleSheet(
                f"QToolButton {{ background-color: {qc.name()}; "
                f"border: 1px solid #444; border-radius: 3px; }}"
            )
        else:
            # Unrecognised hex → checkerboard-ish neutral so it's visibly "no color".
            self.color_swatch.setStyleSheet(
                "QToolButton { background-color: transparent; "
                "border: 1px dashed #666; border-radius: 3px; }"
            )

    def _commit_targets(self):
        if self._suppress or self._button is None:
            return
        lines = self.targets_edit.toPlainText().splitlines()
        new = [line.strip() for line in lines if line.strip()]
        if new == self._button.targets:
            return
        self._scene.push_undo()
        self._button.targets = new

    def _vis_scope(self) -> list:
        """Buttons the vis-link assign applies to: every button selected in the
        canvas (so it fans out to a multi-selection), always including the one
        shown in the panel."""
        buttons = []
        scene = self._scene
        if scene is not None and hasattr(scene, "selectedItems"):
            buttons = [it.button for it in scene.selectedItems() if isinstance(it, ButtonItem)]
        if self._button is not None and self._button not in buttons:
            buttons.append(self._button)
        return buttons

    def _apply_vis_node(self, value: str, buttons: list) -> None:
        """Set `vis_node` on every button in `buttons` as one undo step."""
        if not buttons or all(b.vis_node == value for b in buttons):
            return
        self._scene.push_undo()
        for b in buttons:
            b.vis_node = value
        # Re-evaluate visibility now so the change shows without waiting for the
        # next poll tick (relevant when previewing in view mode).
        if hasattr(self._scene, "refresh_visibility"):
            self._scene.refresh_visibility()

    def _commit_vis_node(self):
        if self._suppress or self._button is None:
            return
        new = self.vis_edit.text().strip()
        # Only act when the field actually changed relative to the shown button;
        # this stops a bare focus-out from overwriting other selected buttons
        # that may hold different vis links.
        if new == self._button.vis_node:
            return
        self._apply_vis_node(new, self._vis_scope())

    def _grab_vis_from_selection(self):
        if self._button is None:
            return
        try:
            from .. import maya_link

            names = maya_link.selection_bare_names()
        except ImportError:
            # Standalone PySide test — no Maya selection to grab.
            return
        except Exception as exc:
            print(f"[picker] grab-vis failed: {exc}")
            return
        if not names:
            return
        # Explicit action: fan the grabbed node out to the whole selection.
        self.vis_edit.setText(names[0])
        self._apply_vis_node(names[0], self._vis_scope())

    def _commit_text_scale(self, value: float):
        if self._suppress or self._button is None:
            return
        new = float(value)
        if new == self._button.text_scale:
            return
        self._scene.push_undo()
        self._button.text_scale = new
        if self._item is not None:
            self._item.update()

    def _commit_script(self):
        if self._suppress or self._button is None:
            return
        new = self.script_edit.toPlainText()
        if new == self._button.script:
            return
        self._scene.push_undo()
        self._button.script = new

    def _grab_targets_from_selection(self):
        if self._button is None:
            return
        try:
            from .. import maya_link

            names = maya_link.selection_bare_names()
        except ImportError:
            # Standalone PySide test — no Maya selection to grab.
            return
        except Exception as exc:
            print(f"[picker] grab-selection failed: {exc}")
            return
        # Replace; the user can copy-paste manually if they want to merge.
        self.targets_edit.setPlainText("\n".join(names))
        self._commit_targets()
