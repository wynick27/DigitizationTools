from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QTextEdit

from tools.diff_engine import DiffEngine
from tools.diff_widgets import SharedDiffTextEdit
from tools.markup_support import MarkupPreviewEdit
from tools.markup_support import build_markup_projection, projection_for_rendered_text


def _click_preview(modifier):
    app = QApplication.instance() or QApplication([])
    preview = MarkupPreviewEdit("left")
    preview.setPlainText("alpha beta")
    preview.resize(320, 120)
    preview.show()
    app.processEvents()
    cursor = preview.textCursor()
    cursor.setPosition(3)
    point = preview.cursorRect(cursor).center()
    requests = []
    cursor_positions = []
    preview.patch_click_signal.connect(
        lambda position, push: requests.append((position, push))
    )
    preview.cursorPositionChanged.connect(
        lambda: cursor_positions.append(preview.textCursor().position())
    )
    QTest.mouseClick(
        preview.viewport(), Qt.MouseButton.LeftButton, modifier, point
    )
    app.processEvents()
    preview.close()
    return requests, cursor_positions


def test_ctrl_click_requests_accepting_patch_on_rendered_markdown():
    requests, cursor_positions = _click_preview(
        Qt.KeyboardModifier.ControlModifier
    )
    assert requests and requests[0][1] is False
    assert cursor_positions and cursor_positions[-1] == requests[0][0]


def test_alt_click_requests_pushing_patch_from_rendered_markdown():
    requests, cursor_positions = _click_preview(Qt.KeyboardModifier.AltModifier)
    assert requests and requests[0][1] is True
    assert cursor_positions and cursor_positions[-1] == requests[0][0]


def test_rendered_markdown_position_resolves_to_source_diff_opcode():
    _app = QApplication.instance() or QApplication([])
    left = "**kill** the word"
    right = "**slay** the word"
    result = DiffEngine().compare(left, right, True, "markdown", "markdown")
    editor = SharedDiffTextEdit("left")
    editor.setPlainText(left)
    editor.set_diff_data(result.opcodes, right)
    projection = build_markup_projection(left, "markdown")
    projection = projection_for_rendered_text(projection, "kill the word")
    source_position = projection.map_position(1)
    opcode = editor.get_opcode_at_index(source_position)
    assert opcode is not None
    assert opcode[0] != "equal"
    assert opcode[1] <= source_position <= opcode[2]


def test_rendered_markdown_forwards_undo_and_redo_shortcuts():
    app = QApplication.instance() or QApplication([])
    preview = MarkupPreviewEdit("left")
    preview.show()
    app.processEvents()
    events = []
    preview.undo_source_signal.connect(lambda: events.append("undo"))
    preview.redo_source_signal.connect(lambda: events.append("redo"))
    QTest.keyClick(preview, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(preview, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    preview.close()
    assert events == ["undo", "redo"]


def test_rendered_location_highlight_keeps_diff_selections():
    app = QApplication.instance() or QApplication([])
    preview = MarkupPreviewEdit("left")
    preview.setPlainText("alpha\nbeta")
    base = QTextEdit.ExtraSelection()
    base.cursor = preview.textCursor()
    base.cursor.setPosition(0)
    base.cursor.setPosition(5, QTextCursor.MoveMode.KeepAnchor)
    preview.set_markup_selections([base])
    preview.highlight_line_at_index(7)
    assert len(preview.extraSelections()) == 2
    preview.clear_location_highlight()
    assert len(preview.extraSelections()) == 1
    preview.close()


def test_source_position_maps_to_bold_rendered_character_in_one_step():
    source = "intro\n**target** word"
    projection = build_markup_projection(source, "markdown")
    rendered = "intro\ntarget word"
    projection = projection_for_rendered_text(projection, rendered)
    source_position = source.index("target") + 3
    rendered_position = projection.map_source_position(source_position)
    assert rendered[rendered_position] == source[source_position] == "g"
