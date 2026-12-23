"""A window with one of each common control to try Wingsuit on. It writes what happens to it as JSON lines and closes
by itself. Usage: window.py LOG_FILE SECONDS"""

import json
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QWidget,
)


def main() -> None:
    log = open(sys.argv[1], "a", buffering=1, encoding="utf-8")  # noqa: SIM115  (open for as long as the window is)

    def note(event: str, **data: object) -> None:
        log.write(json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")

    app = QApplication([])
    window = QMainWindow()
    window.setWindowTitle("Wingsuit test window")
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    body = QWidget()
    grid = QGridLayout(body)
    name, notes = QLineEdit(), QPlainTextEdit()
    name.setAccessibleName("Name")
    notes.setAccessibleName("Notes")
    secret = QLineEdit("hunter2")
    secret.setEchoMode(QLineEdit.EchoMode.Password)
    secret.setAccessibleName("Password")
    name.textChanged.connect(lambda t: note("name", text=t))
    name.returnPressed.connect(lambda: note("enter"))
    notes.textChanged.connect(lambda: note("notes", text=notes.toPlainText()))
    grid.addWidget(QLabel("Fill in the form"), 0, 0, 1, 2)
    for row, (label, widget) in enumerate((("Name", name), ("Password", secret), ("Notes", notes)), 1):
        grid.addWidget(QLabel(label), row, 0)
        grid.addWidget(widget, row, 1)
    check = QCheckBox("Wrap lines")
    check.toggled.connect(lambda on: note("check", on=on))
    combo = QComboBox()
    combo.addItems(["Small", "Medium", "Large"])
    combo.setAccessibleName("Size")
    combo.currentTextChanged.connect(lambda t: note("size", text=t))
    items = QListWidget()
    items.addItems([f"Row {i}" for i in range(1, 41)])
    items.setAccessibleName("Rows")
    items.currentTextChanged.connect(lambda t: note("row", text=t))
    items.verticalScrollBar().valueChanged.connect(lambda v: note("scroll", value=v))
    grid.addWidget(check, 8, 0, 1, 2)  # as wide as the window, though only its left end reacts
    grid.addWidget(combo, 4, 1)
    grid.addWidget(items, 5, 0, 1, 2)
    volume = QSlider(Qt.Orientation.Horizontal)
    volume.setAccessibleName("Volume")
    volume.valueChanged.connect(lambda v: note("volume", value=v))
    grid.addWidget(volume, 7, 0, 1, 2)
    for column, text in enumerate(("Save", "Send")):
        button = QPushButton(text)
        button.clicked.connect(lambda _=False, t=text: note("button", text=t))
        grid.addWidget(button, 6, column)
    window.setCentralWidget(body)
    window.resize(420, 520)
    area = app.primaryScreen().availableGeometry()
    window.move(area.right() - 440, area.bottom() - 570)
    window.show()
    note("ready", hwnd=int(window.winId()))
    QTimer.singleShot(int(float(sys.argv[2]) * 1000), app.quit)
    app.exec()


main()
