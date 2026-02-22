#!/usr/bin/env python3
from __future__ import annotations

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    try:
        from PySide6 import QtWebEngineWidgets as _QtWebEngineWidgets

        QtWebEngineWidgets = _QtWebEngineWidgets
    except Exception:
        QtWebEngineWidgets = None
except ImportError:
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets
        try:
            from PyQt6 import QtWebEngineWidgets as _QtWebEngineWidgets

            QtWebEngineWidgets = _QtWebEngineWidgets
        except Exception:
            QtWebEngineWidgets = None
    except ImportError as exc:
        raise SystemExit(
            "Qt bindings not installed. Install one of: PySide6 or PyQt6."
        ) from exc

QT_SIGNAL = QtCore.Signal if hasattr(QtCore, "Signal") else QtCore.pyqtSignal
DISPLAY_ROLE = QtCore.Qt.ItemDataRole.DisplayRole
ORIENTATION_HORIZONTAL = QtCore.Qt.Orientation.Horizontal
