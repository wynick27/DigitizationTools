"""Optional VL-1.8 controls, isolated from the project settings dialog."""
import json

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QWidget, QFormLayout, QCheckBox, QComboBox, QLineEdit, QLabel
from ocr.paddle_options import OPTIONS, validate_options


class PaddleOptionsWidget(QWidget):
    changed = pyqtSignal()

    def __init__(self, config, language="zh", parent=None):
        super().__init__(parent)
        self.chinese = language != "en"
        self.controls = {}
        layout = QFormLayout(self)
        default = "服务端默认" if self.chinese else "Server default"
        for key, label, kind in OPTIONS:
            value = config.get(key)
            if kind is bool:
                control = QCheckBox()
                control.setTristate(True)
                control.setCheckState(Qt.CheckState.PartiallyChecked if value is None else
                                      Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
                control.setToolTip(default)
                control.checkStateChanged.connect(self.changed.emit)
            elif isinstance(kind, tuple):
                control = QComboBox()
                control.addItem(default, None)
                for choice in kind:
                    control.addItem(choice, choice)
                control.setCurrentIndex(max(0, control.findData(value)))
                control.currentIndexChanged.connect(self.changed.emit)
            else:
                control = QLineEdit("" if value is None else json.dumps(value, ensure_ascii=False))
                control.setPlaceholderText(default)
                control.setToolTip(key + (" (JSON)" if kind not in (int, float) else ""))
                control.editingFinished.connect(self.changed.emit)
            self.controls[key] = control
            layout.addRow(label if self.chinese else key, control)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addRow(self.error)

    def values(self):
        result = {}
        try:
            for key, label, kind in OPTIONS:
                control = self.controls[key]
                if kind is bool:
                    state = control.checkState()
                    value = None if state == Qt.CheckState.PartiallyChecked else state == Qt.CheckState.Checked
                elif isinstance(kind, tuple):
                    value = control.currentData()
                else:
                    text = control.text().strip()
                    value = json.loads(text) if text else None
                result[key] = value
            validate_options(result)
        except (ValueError, TypeError) as exc:
            self.error.setText(("参数无效，未保存：" if self.chinese else "Invalid options, not saved: ") + str(exc))
            raise ValueError(str(exc)) from exc
        self.error.clear()
        return result
