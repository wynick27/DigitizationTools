from tools.markdown_editing import (
    heading_level_at,
    set_heading_level,
    toggle_inline_marker,
)


def test_inline_markers_wrap_and_unwrap_selection():
    text, start, end = toggle_inline_marker("alpha beta", 6, 10, "**")
    assert text == "alpha **beta**"
    assert text[start:end] == "beta"
    text, start, end = toggle_inline_marker(text, start, end, "**")
    assert text == "alpha beta"
    assert text[start:end] == "beta"


def test_italic_inside_bold_becomes_bold_italic():
    text, start, end = toggle_inline_marker("**word**", 2, 6, "*")
    assert text == "***word***"
    assert text[start:end] == "word"


def test_heading_level_changes_selected_lines_without_reformatting_body():
    source = "intro\n## first\nsecond\noutro"
    start = source.index("first")
    end = source.index("outro") - 1
    updated, selection_start, selection_end = set_heading_level(
        source, start, end, 3
    )
    assert updated == "intro\n### first\n### second\noutro"
    assert updated[selection_start:selection_end] == "### first\n### second"
    assert heading_level_at(updated, updated.index("second")) == 3


def test_heading_level_zero_removes_heading_marker():
    updated, _start, _end = set_heading_level("  #### title", 8, 8, 0)
    assert updated == "  title"


def test_bold_merges_a_partially_bold_selection():
    source = "**alpha** beta"
    updated, start, end = toggle_inline_marker(source, 2, len(source), "**")
    assert updated == "**alpha beta**"
    assert updated[start:end] == "alpha beta"


def test_bold_normalizes_an_embedded_bold_span():
    source = "alpha **beta** gamma"
    updated, start, end = toggle_inline_marker(source, 0, len(source), "**")
    assert updated == "**alpha beta gamma**"
    assert updated[start:end] == "alpha beta gamma"


def test_bold_can_be_removed_from_part_of_a_bold_span():
    source = "**alpha beta**"
    updated, start, end = toggle_inline_marker(source, 8, 12, "**")
    assert updated == "**alpha** beta"
    assert updated[start:end] == "beta"


def test_bold_normalizes_underscore_strong_markup_too():
    source = "__alpha__ beta"
    updated, start, end = toggle_inline_marker(source, 2, len(source), "**")
    assert updated == "**alpha beta**"
    assert updated[start:end] == "alpha beta"
