import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PyQt6.QtWidgets import QApplication, QTableView
from tools.diff_widgets import SharedDiffTextEdit
from tools.headword_view import HeadwordCompareView
from tools.headword_matching import HeadwordProfile, extract_pages_headwords, compare_headword_items


class NavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_image_click_selects_entry_and_body_character(self):
        text = '>alpha first body\n>beta second body'
        pages = {1: text}
        result = extract_pages_headwords(pages, HeadwordProfile(r'^>(\w+)', 1))
        rows = compare_headword_items(result.items, [])
        from tools.headword_view import HeadwordTableModel
        model = HeadwordTableModel()
        model.set_rows(rows)
        table = QTableView()
        table.setModel(model)
        editor = SharedDiffTextEdit()
        editor.setPlainText(' second body')
        main = SimpleNamespace(current_loaded_page=1, ocr_text_full=text, statusBar=lambda: Mock())
        view = SimpleNamespace(
            mainwindow=main, table=table, table_model=model, left_body=editor,
            render_body_check=SimpleNamespace(isChecked=lambda: False),
            _side_state=lambda side: (result, None, pages),
        )
        self.assertTrue(HeadwordCompareView.locate_ocr_position(view, text.index('second')))
        self.assertEqual(table.currentIndex().row(), 1)
        self.assertEqual(editor.textCursor().position(), 1)

    def test_row_double_click_uses_paged_side_for_structured_column(self):
        row = {'left_page': 3, 'left_item': SimpleNamespace(page=3, start=42), 'right_page': None}
        locate = Mock()
        view = SimpleNamespace(table_model=SimpleNamespace(row_at=lambda _: row), _locate_page_position=locate)
        index = SimpleNamespace(row=lambda: 0, column=lambda: 3)
        HeadwordCompareView.on_double_click(view, index)
        locate.assert_called_once_with('left', 3, 42)

    def test_page_location_highlights_image_without_hidden_editor_focus(self):
        image = Mock()
        main = SimpleNamespace(
            goto_page=Mock(), ocr_text_full='alpha body', image_view=image,
            find_ocr_bbox_entries_for_index=lambda index: [('word', (1, 2, 11, 22))],
        )
        view = SimpleNamespace(mainwindow=main, _side_state=lambda side: (None, None, {1: 'alpha body'}))
        HeadwordCompareView._locate_page_position(view, 'left', 1, 6)
        image.set_highlight_bboxes.assert_called_once_with([(1, 2, 10, 20, 'word')], ensure_visible=True)
