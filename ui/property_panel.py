"""PropertyPanel — edits the currently-selected button's attrs.

Lives in the right pane of the main window. Edits commit on focus-out.
Pure Qt; no Maya imports.
"""

from typing import Optional

from .. import schema as schema_mod
from .button_item import ButtonItem
from .qt import QtCore, QtGui, QtWidgets, Qt


class _MultiLineEdit(QtWidgets.QPlainTextEdit):
    """QPlainTextEdit that emits a Qt-signal when it loses focus, so the
    parent panel can commit the new value at the same moment QLineEdit
    fields commit on `editingFinished`."""

    editing_finished = QtCore.Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editing_finished.emit()


class PropertyPanel(QtWidgets.QWidget):
    def __init__(self, scene, parent=None):
        super().__init__(parent)
        self._scene = scene  # used for id-uniqueness check
        self._button: Optional[schema_mod.Button] = None
        self._item: Optional[ButtonItem] = None
        self._suppress: bool = False  # blocks commits while we're populating

        layout = QtWidgets.QFormLayout(self)
        layout.setLabelAlignment(Qt.AlignRight)
        layout.setContentsMargins(8, 8, 8, 8)

        self.id_edit = QtWidgets.QLineEdit()
        self.id_edit.editingFinished.connect(self._commit_id)
        layout.addRow("ID", self.id_edit)

        self.x_spin = QtWidgets.QDoubleSpinBox()
        self.x_spin.setRange(-100000.0, 100000.0)
        self.x_spin.setDecimals(2)
        self.x_spin.setSingleStep(1.0)
        self.x_spin.valueChanged.connect(self._commit_position)

        self.y_spin = QtWidgets.QDoubleSpinBox()
        self.y_spin.setRange(-100000.0, 100000.0)
        self.y_spin.setDecimals(2)
        self.y_spin.setSingleStep(1.0)
        self.y_spin.valueChanged.connect(self._commit_position)

        pos_container = QtWidgets.QWidget()
        pos_layout = QtWidgets.QHBoxLayout(pos_container)
        pos_layout.setContentsMargins(0, 0, 0, 0)
        pos_layout.setSpacing(4)
        pos_layout.addWidget(QtWidgets.QLabel("X"))
        pos_layout.addWidget(self.x_spin, 1)
        pos_layout.addWidget(QtWidgets.QLabel("Y"))
        pos_layout.addWidget(self.y_spin, 1)
        layout.addRow("Position", pos_container)

        self.label_edit = QtWidgets.QLineEdit()
        self.label_edit.editingFinished.connect(self._commit_label)
        layout.addRow("Label", self.label_edit)

        self.color_edit = QtWidgets.QLineEdit()
        self.color_edit.setPlaceholderText("#88ccff")
        self.color_edit.editingFinished.connect(self._commit_color)

        self.color_swatch = QtWidgets.QToolButton()
        self.color_swatch.setFixedSize(22, 22)
        self.color_swatch.setToolTip("Pick color…")
        self.color_swatch.setAutoRaise(False)
        self.color_swatch.clicked.connect(self._pick_color)

        color_container = QtWidgets.QWidget()
        color_layout = QtWidgets.QHBoxLayout(color_container)
        color_layout.setContentsMargins(0, 0, 0, 0)
        color_layout.setSpacing(4)
        color_layout.addWidget(self.color_swatch)
        color_layout.addWidget(self.color_edit, 1)
        layout.addRow("Color", color_container)

        self.text_scale_spin = QtWidgets.QDoubleSpinBox()
        self.text_scale_spin.setRange(0.5, 4.0)
        self.text_scale_spin.setSingleStep(0.1)
        self.text_scale_spin.setDecimals(1)
        self.text_scale_spin.setValue(1.0)
        self.text_scale_spin.setToolTip(
            "Multiplier on the auto-computed label font size. 1.0 keeps the default."
        )
        self.text_scale_spin.valueChanged.connect(self._commit_text_scale)
        layout.addRow("Text size", self.text_scale_spin)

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

        targets_container = QtWidgets.QWidget()
        targets_layout = QtWidgets.QVBoxLayout(targets_container)
        targets_layout.setContentsMargins(0, 0, 0, 0)
        targets_layout.setSpacing(4)
        targets_layout.addWidget(self.targets_edit)
        targets_layout.addWidget(self.grab_btn)
        layout.addRow("Targets", targets_container)

        self.script_edit = _MultiLineEdit()
        self.script_edit.setPlaceholderText(
            "Optional Python script run after the targets are selected.\n"
            "Use cmds.ls(sl=1) to see the selection."
        )
        mono = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
        self.script_edit.setFont(mono)
        # ~5 lines tall by default; the splitter still lets the user resize.
        self.script_edit.setMinimumHeight(QtGui.QFontMetrics(mono).lineSpacing() * 5 + 12)
        self.script_edit.editing_finished.connect(self._commit_script)
        layout.addRow("Script", self.script_edit)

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
                self.x_spin.setValue(0.0)
                self.y_spin.setValue(0.0)
                self.label_edit.clear()
                self.color_edit.clear()
                self._update_swatch("")
                self.text_scale_spin.setValue(1.0)
                self.targets_edit.clear()
                self.script_edit.clear()
                return
            self.id_edit.setText(button.id)
            self.x_spin.setValue(button.position[0])
            self.y_spin.setValue(button.position[1])
            self.label_edit.setText(button.label)
            self.color_edit.setText(button.color)
            self._update_swatch(button.color)
            self.text_scale_spin.setValue(button.text_scale)
            self.targets_edit.setPlainText("\n".join(button.targets))
            self.script_edit.setPlainText(button.script)
        finally:
            self._suppress = False

    def refresh_position(self, button: schema_mod.Button) -> None:
        """Re-sync the X/Y fields from `button.position`. Called by the
        main window when a canvas drag moves a button; we only update if
        the moved button is the one currently shown."""
        if button is not self._button:
            return
        self._suppress = True
        try:
            self.x_spin.setValue(button.position[0])
            self.y_spin.setValue(button.position[1])
        finally:
            self._suppress = False

    def _commit_position(self):
        if self._suppress or self._button is None or self._item is None:
            return
        new_x = float(self.x_spin.value())
        new_y = float(self.y_spin.value())
        # setPos triggers ItemPositionHasChanged in ButtonItem, which
        # writes back to button.position and emits PickerScene.button_moved.
        self._item.setPos(QtCore.QPointF(new_x, new_y))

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
        self._button.id = new_id

    def _commit_label(self):
        if self._suppress or self._button is None:
            return
        self._button.label = self.label_edit.text()
        if self._item is not None:
            self._item.update()

    def _commit_color(self):
        if self._suppress or self._button is None:
            return
        self._button.color = self.color_edit.text().strip()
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
        self._button.targets = [line.strip() for line in lines if line.strip()]

    def _commit_text_scale(self, value: float):
        if self._suppress or self._button is None:
            return
        self._button.text_scale = float(value)
        if self._item is not None:
            self._item.update()

    def _commit_script(self):
        if self._suppress or self._button is None:
            return
        self._button.script = self.script_edit.toPlainText()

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
