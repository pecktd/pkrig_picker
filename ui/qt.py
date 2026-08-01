"""Minimal PySide2/PySide6 compatibility shim.

Tries PySide6 first (Maya 2025+); falls back to PySide2 (Maya 2022-2024).
Exposes QtCore, QtGui, QtWidgets, Qt, wrapInstance, and a QT_VERSION marker.
"""

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt
    from shiboken6 import wrapInstance

    QT_VERSION = 6
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets
    from PySide2.QtCore import Qt
    from shiboken2 import wrapInstance

    QT_VERSION = 5
    # Qt5: QAction lives in QtWidgets; in Qt6 it moved to QtGui. Re-expose
    # so call sites can always use QtGui.QAction.
    QtGui.QAction = QtWidgets.QAction


__all__ = ["QtCore", "QtGui", "QtWidgets", "Qt", "wrapInstance", "QT_VERSION"]
