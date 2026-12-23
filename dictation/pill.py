"""Thin PySide6 pill widget — renders a PillView, never steals focus.

Frameless, always-on-top, tool window with WA_ShowWithoutActivating so that
showing/updating it never pulls focus away from the app being dictated into
(critical — the injector targets the previously focused window). All display
logic lives in PillModel; this just paints it.
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .pill_model import PillModel, PillView


class Pill(QtWidgets.QWidget):
    def __init__(self, model: PillModel) -> None:
        flags = (
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.Tool
            | QtCore.Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)
        self._model = model
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(QtCore.Qt.NoFocus)

        self._dot = QtWidgets.QLabel()
        self._dot.setFixedSize(10, 10)
        self._label = QtWidgets.QLabel()
        self._partial = QtWidgets.QLabel()
        self._partial.setStyleSheet("color: #cccccc; font-size: 11px;")
        self._label.setStyleSheet("color: #ffffff; font-size: 12px; font-weight: 600;")

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(10, 6, 12, 6)
        row.setSpacing(8)
        row.addWidget(self._dot)
        row.addWidget(self._label)
        row.addWidget(self._partial)

        self._frame = QtWidgets.QFrame()
        self._frame.setObjectName("pillFrame")
        self._frame.setStyleSheet(
            "#pillFrame { background: rgba(28,28,30,0.92); border-radius: 13px; }"
        )
        self._frame.setLayout(row)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._frame)

        self._place_bottom_center()
        self.render_view(model.view())

    def _place_bottom_center(self) -> None:
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.center().x() - self.width() // 2
        y = geo.bottom() - self.height() - 48
        self.move(max(geo.left(), x), y)

    def _dot_pixmap(self, color: str) -> QtGui.QPixmap:
        pm = QtGui.QPixmap(10, 10)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setBrush(QtGui.QColor(color))
        p.setPen(QtCore.Qt.NoPen)
        p.drawEllipse(0, 0, 10, 10)
        p.end()
        return pm

    @QtCore.Slot()
    def render_view(self, view: PillView) -> None:
        if not view.visible:
            self.hide()
            return
        self._dot.setPixmap(self._dot_pixmap(view.dot_color))
        self._label.setText(view.label)
        self._label.setVisible(bool(view.label))
        self._partial.setText(view.partial)
        self._partial.setVisible(bool(view.partial))
        # A top-level window won't shrink from adjustSize() alone once it has
        # grown; force it back to the layout's current hint so the pill tracks
        # the text down as well as up.
        self.layout().activate()
        self.resize(self.sizeHint())
        self._place_bottom_center()
        if not self.isVisible():
            self.show()

    def refresh(self) -> None:
        self.render_view(self._model.view())
