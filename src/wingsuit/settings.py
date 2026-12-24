"""The settings window."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from wingsuit import theme
from wingsuit.config import MODES, PACES, SCOPES, SHORTCUTS
from wingsuit.controls import TARGET, Button
from wingsuit.inputs import BadKey, parse_chord
from wingsuit.voice import SIZES, microphones

EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
WIDTH = 560


class Choice(QComboBox):
    def paintEvent(self, e: QPaintEvent) -> None:
        super().paintEvent(e)
        p = QPainter(self)  # a style sheet takes the arrow away
        p.drawPixmap(self.width() - 27, (self.height() - 20) // 2,
                     theme.picture("down", theme.current().muted, 20, self.devicePixelRatioF()))
        p.end()

    def wheelEvent(self, e: QWheelEvent) -> None:
        e.ignore()  # it scrolls the window, and never changes a setting by accident


class Check(QCheckBox):
    """Drawn here, because the Windows style ticks in the system's accent colour whatever the style sheet says."""

    def paintEvent(self, _: QPaintEvent) -> None:
        t, on = theme.current(), self.isChecked()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(4.5, (self.height() - 17) / 2, 17, 17)
        if self.hasFocus():
            p.setPen(QPen(QColor(t.focus), 2))
            p.drawRoundedRect(box.adjusted(-3.5, -3.5, 3.5, 3.5), 8, 8)
        p.setPen(QPen(QColor(t.accent if on else t.edge), 1.2))
        p.setBrush(QColor(t.accent if on else t.raised))
        p.drawRoundedRect(box, 4.5, 4.5)
        if on:
            p.setPen(QPen(QColor(t.on_accent), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            x, y = box.x(), box.y()
            p.drawPolyline([QPointF(x + 4.4, y + 8.8), QPointF(x + 7.3, y + 11.7), QPointF(x + 12.8, y + 5.6)])
        p.setPen(QColor(t.ink))
        p.drawText(self.rect().adjusted(30, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        p.end()


class Settings(QDialog):
    saved = Signal(dict)

    def __init__(self, settings: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wingsuit settings")
        self.setWindowIcon(theme.logo_icon())
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.shortcut = self._choice(form, "Shortcut", SHORTCUTS, settings["shortcut"], free=True)
        self._hint(form, "Tap it to open the bar. Hold it to talk, let go to send.")
        self.mode = self._choice(form, "It may act", list(MODES), settings["mode"], names=list(MODES.values()))
        self.scope = self._choice(form, "It may see", list(SCOPES), settings["scope"], names=list(SCOPES.values()))
        self._scope = self.scope.currentData()
        self._hint(form, "Whatever it sees goes to your model's provider and stays in Freehand's session. Controls only "
                         "still sends their names, text and values. This limits Wingsuit, not Freehand's own shell.")
        self.pace = self._choice(form, "Mouse pace", list(PACES), settings["pace"], names=[p.capitalize() for p in PACES])
        self.model = self._choice(form, "Model", [settings["model"]] if settings["model"] else [], settings["model"],
                                  free=True)
        self.model.lineEdit().setPlaceholderText("Freehand's own default")
        self.effort = self._choice(form, "Thinking", EFFORTS, settings["effort"])
        self._hint(form, "Less thinking answers faster. A new model or effort starts a new conversation.")
        self.idle_resume = self._check(form, "Go on by itself after I touched the mouse or keyboard",
                                       settings["idle_resume"])
        self._hint(form, "Pause and Take over always wait until you press Resume.")
        self.speak = self._check(form, "Read replies aloud", settings["speak"])
        self.recordable = self._check(form, "Show the bar and drawings in screenshots and recordings",
                                      settings["recordable"])
        self.voice_model = self._choice(form, "Speech model", list(SIZES), settings["voice_model"],
                                        names=[f"{name}, {size}" for name, size in SIZES.items()])
        found = microphones()
        self.microphone = self._choice(form, "Microphone", ["", *found], settings["microphone"],
                                       names=["Windows' default", *found])
        self.private = self._text(form, "Private apps", "\n".join(settings["private"]), 84)
        self._hint(form, "One per line, part of the app's name or window title. They are never read, shown or used.")
        self.instructions = self._text(form, "About you", settings["instructions"], 76)
        self.instructions.setPlaceholderText("For example: my name is Sam. Answer in Indonesian.")

        self.problem = QLabel(objectName="problem")
        self.problem.hide()
        buttons = QDialogButtonBox()
        buttons.addButton(Button("Save", "main"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(Button("Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        body, area = QWidget(), QScrollArea()
        form.setContentsMargins(0, 0, 12, 0)
        body.setLayout(form)
        area.setWidget(body)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.viewport().setAutoFillBackground(False)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 12, 20)
        column.setSpacing(16)
        column.addWidget(area, 1)
        column.addWidget(self.problem)
        column.addWidget(buttons)
        self.retheme()
        theme.Watch(self).changed.connect(self.retheme)
        wanted = form.totalHeightForWidth(WIDTH - 36) + buttons.sizeHint().height() + 56
        self.resize(WIDTH, min(wanted, self.screen().availableGeometry().height() - 60))

    def retheme(self) -> None:
        t = theme.current()
        self.setStyleSheet(theme.style(t) + f"""
            QDialog {{ background: {t.back}; }}
            QComboBox, QPlainTextEdit {{ background: {t.raised}; border: 1px solid {t.edge}; border-radius: 8px;
                padding: 8px; selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
            QComboBox:focus, QPlainTextEdit:focus {{ border: 2px solid {t.focus}; padding: 7px; }}
            QComboBox::drop-down {{ border: 0; width: 28px; }}
            QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
            QComboBox QAbstractItemView {{ background: {t.back}; border: 1px solid {t.edge}; }}
            QLabel#problem {{ color: {t.stop}; }}
            QPushButton {{ min-width: 76px; }}""")

    def _choice(self, form: QFormLayout, label: str, values: Any, value: str, names: list[str] | None = None,
                free: bool = False) -> QComboBox:
        box = Choice()
        box.setEditable(free)
        for v, name in zip(values, names or values, strict=True):
            box.addItem(name, v)
        if free:
            box.lineEdit().setTextMargins(-4, 0, 0, 0)  # in line with the boxes that cannot be typed in
            box.setCurrentText(value)
        else:
            box.setCurrentIndex(max(0, box.findData(value)))
        box.setAccessibleName(label)
        form.addRow(label, box)
        return box

    def _check(self, form: QFormLayout, label: str, on: bool) -> QCheckBox:
        box = Check(label)
        box.setMinimumHeight(TARGET)
        box.setChecked(on)
        form.addRow("", box)
        return box

    def _text(self, form: QFormLayout, label: str, text: str, height: int) -> QPlainTextEdit:
        box = QPlainTextEdit(text)
        box.setFixedHeight(height)
        box.setTabChangesFocus(True)
        box.setAccessibleName(label)
        form.addRow(label, box)
        return box

    def _hint(self, form: QFormLayout, text: str) -> None:
        hint = QLabel(text, objectName="hint")
        hint.setWordWrap(True)
        form.addRow("", hint)

    def offer_models(self, models: list[str]) -> None:
        chosen = self.model.currentText()
        self.model.clear()
        self.model.addItems(models)
        self.model.setCurrentText(chosen)

    def _save(self) -> None:
        shortcut = self.shortcut.currentText().strip().lower().replace(" ", "")
        try:
            if len(parse_chord(shortcut)) < 2:
                raise BadKey("A shortcut needs Ctrl, Alt, Shift or Win and one more key.")
        except BadKey as exc:
            self.problem.setText(str(exc))
            self.problem.show()
            return
        # Left alone here, it may have been changed in the bar meanwhile, and must not come back.
        scope = {} if self.scope.currentData() == self._scope else {"scope": self.scope.currentData()}
        self.saved.emit({
            **scope,
            "shortcut": shortcut, "mode": self.mode.currentData(), "pace": self.pace.currentData(),
            "model": self.model.currentText().strip(), "effort": self.effort.currentData(),
            "idle_resume": self.idle_resume.isChecked(), "speak": self.speak.isChecked(),
            "recordable": self.recordable.isChecked(), "voice_model": self.voice_model.currentData(),
            "microphone": self.microphone.currentData(), "instructions": self.instructions.toPlainText().strip(),
            "private": [line.strip() for line in self.private.toPlainText().splitlines() if line.strip()],
        })
        self.accept()
