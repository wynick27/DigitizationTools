"""HTML table to standard or cell_row_span Markdown conversion."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser


TABLE_MODE_PRESERVE = "preserve"
TABLE_MODE_SIMPLE = "simple"
TABLE_MODE_EXTENDED = "extended"


@dataclass
class _Cell:
    text: str
    colspan: int = 1
    rowspan: int = 1
    header: bool = False
    valign: str = "middle"


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._row = None
        self._cell = None
        self._parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attributes = {str(key).lower(): value for key, value in attrs}
        if tag == "tr":
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._parts = []
            self._cell = _Cell(
                "",
                max(1, _positive_int(attributes.get("colspan"))),
                max(1, _positive_int(attributes.get("rowspan"))),
                tag == "th",
                str(attributes.get("valign") or "middle").lower(),
            )
        elif tag == "br" and self._cell is not None:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"td", "th"} and self._cell is not None:
            self._cell.text = "".join(self._parts)
            self._row.append(self._cell)
            self._cell = None
            self._parts = []
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._parts.append(data)


def _positive_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 1


def _cell_text(value):
    lines = [re.sub(r"\s+", " ", line).strip() for line in str(value).splitlines()]
    text = "<br>".join(line for line in lines if line)
    text = text.replace("\\", "\\\\").replace("|", "\\|")
    if re.fullmatch(r"_[\s_^=]*_", text):
        text += "&#20;"
    return text


def _rowspan_marker(valign):
    if valign == "top":
        return "_^_"
    if valign == "bottom":
        return "_=_"
    return "__"


def _table_grid(rows):
    grid = []
    anchors = []
    width = 0
    occupied = {}
    for row_index, row in enumerate(rows):
        slots = {}
        column = 0
        for cell in row:
            while (row_index, column) in occupied:
                column += 1
            anchor = {
                "cell": cell,
                "row": row_index,
                "column": column,
            }
            anchors.append(anchor)
            slots[column] = ("cell", anchor)
            for offset in range(1, cell.colspan):
                slots[column + offset] = ("colspan", anchor)
            for row_offset in range(1, cell.rowspan):
                for column_offset in range(cell.colspan):
                    occupied[(row_index + row_offset, column + column_offset)] = anchor
            column += cell.colspan
        for (target_row, target_column), anchor in occupied.items():
            if target_row != row_index or target_column in slots:
                continue
            cell = anchor["cell"]
            last_row = anchor["row"] + cell.rowspan - 1
            slots[target_column] = (
                "rowspan_end" if row_index == last_row else "rowspan_gap",
                anchor,
            )
        width = max(width, max(slots, default=-1) + 1)
        grid.append(slots)
    return grid, anchors, width


def _markdown_row(slots, width):
    parts = []
    for column in range(width):
        kind, anchor = slots.get(column, ("empty", None))
        if kind == "colspan":
            parts.append("")
        elif kind == "rowspan_end":
            parts.append(_rowspan_marker(anchor["cell"].valign))
        elif kind == "rowspan_gap":
            parts.append(" ")
        elif kind == "cell":
            parts.append(_cell_text(anchor["cell"].text))
        else:
            parts.append(" ")

    output = ""
    for column, value in enumerate(parts):
        if column and value == "":
            output += "|"
        else:
            output += f"| {value} "
    return output + "|"


def html_table_to_markdown(table_html, extended=False):
    parser = _TableParser()
    try:
        parser.feed(table_html)
        parser.close()
    except Exception:
        return None
    if not parser.rows:
        return None
    has_span = any(
        cell.colspan > 1 or cell.rowspan > 1
        for row in parser.rows
        for cell in row
    )
    if has_span and not extended:
        return None

    grid, _anchors, width = _table_grid(parser.rows)
    if width <= 0:
        return None
    lines = [_markdown_row(grid[0], width)]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    lines.extend(_markdown_row(row, width) for row in grid[1:])
    return "\n".join(lines)


def convert_html_tables(source, mode=TABLE_MODE_PRESERVE):
    """Convert HTML tables and return ``(text, converted_count)``."""
    if mode not in {TABLE_MODE_SIMPLE, TABLE_MODE_EXTENDED}:
        return source, 0
    converted = 0

    def replace(match):
        nonlocal converted
        markdown = html_table_to_markdown(
            match.group(0),
            extended=mode == TABLE_MODE_EXTENDED,
        )
        if markdown is None:
            return match.group(0)
        converted += 1
        return "\n" + markdown + "\n"

    result = re.sub(
        r"<table\b[^>]*>.*?</table\s*>",
        replace,
        source,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return result, converted
