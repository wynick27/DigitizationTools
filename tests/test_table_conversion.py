from tools.diff_engine import DiffEngine, map_scroll_position_through_opcodes
from tools.markup_support import build_markup_projection
from tools.table_conversion import (
    TABLE_MODE_EXTENDED,
    TABLE_MODE_SIMPLE,
    convert_html_tables,
)


SIMPLE_TABLE = (
    "<table><tr><td>larger 大</td><td>fruit 水果</td></tr>"
    "<tr><td>smaller 小</td><td>berry 浆果</td></tr></table>"
)
SPAN_TABLE = (
    "<table><tr><th colspan='2'>Head</th><th>Tail</th></tr>"
    "<tr><td rowspan='2' valign='top'>A</td><td>B</td><td>C</td></tr>"
    "<tr><td>D</td><td>E</td></tr></table>"
)


def test_simple_mode_preserves_spanned_tables():
    converted, count = convert_html_tables(SPAN_TABLE, TABLE_MODE_SIMPLE)
    assert count == 0
    assert converted == SPAN_TABLE


def test_extended_mode_uses_cell_row_span_syntax_and_renders_borders():
    converted, count = convert_html_tables(SPAN_TABLE, TABLE_MODE_EXTENDED)
    assert count == 1
    assert "||" in converted
    assert "_^_" in converted

    projection = build_markup_projection(converted, "markdown")
    assert not projection.errors
    assert 'colspan="2"' in projection.rendered_html
    assert 'rowspan="2"' in projection.rendered_html
    assert "border:1px solid" in projection.rendered_html


def test_simple_table_conversion_and_ignored_formatting_whitespace():
    converted, count = convert_html_tables(SIMPLE_TABLE, TABLE_MODE_SIMPLE)
    assert count == 1
    assert "<table" not in converted
    result = DiffEngine().compare(
        "larger 大     fruit 水果",
        "larger 大\tfruit 水果",
        ignore_markup=True,
        mode_left="plain",
        mode_right="plain",
    )
    assert result.ratio == 1.0

    table_result = DiffEngine().compare(
        SIMPLE_TABLE,
        "larger 大 fruit 水果 smaller 小 berry 浆果",
        ignore_markup=True,
        mode_left="html",
        mode_right="plain",
    )
    assert table_result.ratio == 1.0


def test_markdown_markers_do_not_shift_visible_text_differences():
    left = "### A8 ordinary verbs\n\n**kill** /kɪl/ [T1; I∅]"
    right = "A8 ordinary verbs\n\nkill /kil/ [T1; Iθ]"
    result = DiffEngine().compare(
        left,
        right,
        ignore_markup=True,
        mode_left="markdown",
        mode_right="markdown",
    )
    changed = [opcode for opcode in result.opcodes if opcode[0] != "equal"]
    assert [(left[i1:i2], right[j1:j2]) for _, i1, i2, j1, j2 in changed] == [
        ("ɪ", "i"),
        ("∅", "θ"),
    ]


def test_qt_highlighter_marks_the_punctuation_not_the_previous_character():
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QApplication
    from tools.diff_widgets import SharedDiffHighlighter, SharedDiffTextEdit

    app = QApplication.instance() or QApplication([])
    left = "carnage slaughter 屠杀；残杀"
    right = "carnage slaughter 屠杀; 残杀"
    result = DiffEngine().compare(left, right)
    editor = SharedDiffTextEdit("left")
    editor.setPlainText(left)
    highlighter = SharedDiffHighlighter(editor.document())
    highlighter.set_diff_data(result.opcodes, True)
    highlighter.rehighlight()
    app.processEvents()

    red_positions = set()
    wanted = QColor("#ffebe9")
    for value in editor.document().firstBlock().layout().formats():
        if value.format.background().color() == wanted:
            red_positions.update(range(value.start, value.start + value.length))
    punctuation = left.index("；")
    assert punctuation in red_positions
    assert punctuation - 1 not in red_positions


def test_diff_anchor_maps_matching_entry_after_missing_lines():
    left = "intro\n\n**carnage** slaughter 屠杀；残杀\n\n**butchery** killing"
    right = (
        "intro\n\nmissing heading\n\nmissing entry\n\n"
        "carnage slaughter 屠杀; 残杀\n\nbutchery killing"
    )
    result = DiffEngine().compare(left, right)
    mapped = map_scroll_position_through_opcodes(
        result.opcodes, left.index("carnage"), left, right, True
    )
    assert right[mapped:].startswith("carnage")


def test_diff_scroll_anchor_falls_back_for_completely_different_text():
    left = "alpha beta gamma, a page with unrelated English content."
    right = "完全不同的页面；这里没有任何可用于定位的共同文字。"
    result = DiffEngine().compare(left, right)
    assert map_scroll_position_through_opcodes(
        result.opcodes, 15, left, right, True
    ) is None


def test_diff_scroll_anchor_ignores_incidental_punctuation_match():
    left = "completely unrelated left text；"
    right = "另一份完全不同的右侧内容；"
    result = DiffEngine().compare(left, right)
    assert map_scroll_position_through_opcodes(
        result.opcodes, 10, left, right, True
    ) is None
