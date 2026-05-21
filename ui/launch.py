"""Launchers for standalone (testing without Maya) and inside Maya."""
import sys

from .app import PickerWindow
from .qt import QtWidgets, wrapInstance


def _close_existing_pickers() -> None:
    """Close any pre-existing PickerWindow instances on the current
    QApplication. Matches by class name (not `isinstance`) so it still
    works after a module reload — after `importlib.reload(...)` the new
    PickerWindow class object differs from the old one, but leftover
    instances of the old class still need to be cleaned up."""
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        if w.__class__.__name__ == "PickerWindow":
            try:
                w.close()
                w.deleteLater()
            except RuntimeError:
                # Widget already gone; nothing to do.
                pass


def run() -> "PickerWindow":
    """Standalone launcher. Requires PySide2 or PySide6 installed."""
    qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    _close_existing_pickers()
    win = PickerWindow()
    win.show()
    qt_app.exec_() if hasattr(qt_app, "exec_") else qt_app.exec()
    return win


def maya_run() -> "PickerWindow":
    """Open inside Maya, parented to the main window. Closes any prior instance."""
    _close_existing_pickers()
    parent = _maya_main_window()
    win = PickerWindow(parent=parent)
    win.show()
    return win


def _maya_main_window():
    from maya import OpenMayaUI as omui

    ptr = omui.MQtUtil.mainWindow()
    if ptr is None:
        return None
    return wrapInstance(int(ptr), QtWidgets.QWidget)
