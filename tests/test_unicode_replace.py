import unittest
from unittest.mock import Mock

from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QApplication, QPlainTextEdit

from find_replace.dialogs import FindReplaceDialog
from find_replace.models import to_qt_pos


class UnicodeReplaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = QPlainTextEdit()
        dialog = self.dialog = Mock()
        dialog.get_target_editor.return_value = self.editor
        dialog.rb_left.isChecked.return_value = True
        dialog.chk_case.isChecked.return_value = True
        dialog.chk_regex.isChecked.return_value = False
        dialog.chk_extended.isChecked.return_value = False
        dialog.combo_repl_mode.currentText.return_value = "Normal"
        dialog._replacement_mode.return_value = "Normal"
        dialog._text.side_effect = lambda key: key
        dialog._compile_regex_from_ui.side_effect = lambda: FindReplaceDialog._compile_regex_from_ui(dialog)
        dialog.on_find_next.side_effect = lambda: FindReplaceDialog.on_find_next(dialog)
        dialog.mainwindow.reveal_source_span.side_effect = self.reveal

    def reveal(self, side, start, end):
        text = self.editor.toPlainText()
        cursor = self.editor.textCursor()
        cursor.setPosition(to_qt_pos(text, start))
        cursor.setPosition(to_qt_pos(text, end), QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        return True

    def pair(self, old, new):
        self.dialog.cb_find.currentText.return_value = old
        self.dialog.cb_replace.currentText.return_value = new

    def test_consecutive_find_and_replace(self):
        self.editor.setPlainText("祀前羽羽")
        for old, new in [("祀", "󺠑"), ("羽", "羽"), ("羽", "羽")]:
            self.pair(old, new)
            self.dialog.on_find_next()
            self.assertEqual(self.editor.textCursor().selectedText(), old)
            FindReplaceDialog.on_replace(self.dialog)
        self.assertEqual(self.editor.toPlainText(), "󺠑前羽羽")

    def test_unrelated_selection_is_not_replaced(self):
        self.editor.setPlainText("前羽")
        self.editor.selectAll()
        self.pair("羽", "羽")
        FindReplaceDialog.on_replace(self.dialog)
        self.assertEqual(self.editor.toPlainText(), "前羽")
        self.assertEqual(self.editor.textCursor().selectedText(), "羽")

    def test_batch_and_undo(self):
        self.pair("羽", "羽")
        original = "󺠑前羽\n𠮷羽羽"
        expected = "󺠑前羽\n𠮷羽羽"
        for globally in (False, True):
            self.editor.setPlainText(original)
            window = self.dialog.mainwindow
            window.spin_page.text.return_value = "1"
            window.pages_left = {1: original, 2: original}
            FindReplaceDialog._batch_replace(self.dialog, [1, 2], globally)
            self.assertEqual(self.editor.toPlainText(), expected)
            if globally:
                self.assertEqual(window.pages_left, {1: expected, 2: expected})
            self.editor.undo()
            self.assertEqual(self.editor.toPlainText(), original)

    def test_supplementary_match_and_context(self):
        self.editor.setPlainText("𠮷前󺠑后")
        self.dialog.chk_regex.isChecked.return_value = True
        self.pair("(?<=前)󺠑(?=后)", "祀")
        self.dialog.on_find_next()
        self.assertEqual(self.editor.textCursor().selectedText(), "󺠑")
        FindReplaceDialog.on_replace(self.dialog)
        self.assertEqual(self.editor.toPlainText(), "𠮷前祀后")
