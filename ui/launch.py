"""Launchers for standalone (testing without Maya) and inside Maya."""

import sys
from typing import Optional

from .app import PickerWindow
from .qt import QtWidgets, wrapInstance


_app_instance: Optional["PickerWindow"] = None


def run() -> "PickerWindow":
    """Standalone launcher. Requires PySide2 or PySide6 installed."""
    qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    win = PickerWindow()
    win.show()
    qt_app.exec_() if hasattr(qt_app, "exec_") else qt_app.exec()
    return win


def maya_run() -> "PickerWindow":
    """Open inside Maya as a dockable panel. Closes any prior instance.

    Uses Maya's ``MayaQWidgetDockableMixin`` so the window can be docked to
    the main Maya layout (or left floating). Falls back to a plain floating
    window if the mixin isn't available (very old Maya)."""
    global _app_instance

    try:
        if _app_instance is not None:
            _app_instance.close()
            _app_instance.deleteLater()
    except RuntimeError:
        pass
    _app_instance = None

    try:
        from maya.app.general.mayaMixin import MayaQWidgetDockableMixin
    except ImportError:
        # No mixin (pre-2017-ish); open a plain floating window instead.
        _app_instance = PickerWindow(parent=_maya_main_window())
        _app_instance.show()
        return _app_instance

    # Build a one-off dockable subclass so the standalone PickerWindow stays a
    # pure QMainWindow. MRO: mixin.__init__ runs first, then PickerWindow's.
    class _DockablePickerWindow(MayaQWidgetDockableMixin, PickerWindow):
        pass

    _app_instance = _DockablePickerWindow(parent=_maya_main_window())

    # Delete any leftover workspaceControl from a previous session so Maya
    # doesn't complain that it already exists.
    control = _app_instance.objectName() + "WorkspaceControl"
    _delete_workspace_control(control)

    # dockable=True registers a workspaceControl; retain=False so it isn't
    # persisted/recreated empty on Maya restart.
    _app_instance.show(dockable=True, retain=False)
    return _app_instance


def _delete_workspace_control(name: str) -> None:
    from maya import cmds

    if cmds.workspaceControl(name, exists=True):
        cmds.deleteUI(name)


def _maya_main_window():
    from maya import OpenMayaUI as omui

    ptr = omui.MQtUtil.mainWindow()
    if ptr is None:
        return None
    return wrapInstance(int(ptr), QtWidgets.QWidget)
