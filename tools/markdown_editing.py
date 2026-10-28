"""Small, source-preserving Markdown editing operations."""

from __future__ import annotations

import re


def _wrap_nonspace(value, marker):
    leading = len(value) - len(value.lstrip())
    trailing = len(value) - len(value.rstrip())
    core_end = len(value) - trailing if trailing else len(value)
    core = value[leading:core_end]
    if not core:
        return value, leading, leading
    wrapped = value[:leading] + marker + core + marker + value[core_end:]
    return wrapped, leading + len(marker), leading + len(marker) + len(core)


def _strong_spans(text):
    """Return simple non-nested strong spans, excluding triple emphasis."""
    patterns = (
        re.compile(r"(?<!\*)\*\*(?!\*)(?=\S)(.+?)(?<=\S)(?<!\*)\*\*(?!\*)"),
        re.compile(r"(?<!_)__(?!_)(?=\S)(.+?)(?<=\S)(?<!_)__(?!_)"),
    )
    spans = [
        (match.start(), match.end(), match.start() + 2, match.end() - 2)
        for pattern in patterns
        for match in pattern.finditer(text)
    ]
    return sorted(spans)


def _toggle_strong_marker(text, start, end):
    spans = _strong_spans(text)
    logical_start, logical_end = start, end
    for full_start, full_end, content_start, content_end in spans:
        if full_start <= logical_start <= content_start:
            logical_start = content_start
        if content_end <= logical_end <= full_end:
            logical_end = content_end

    containing = next(
        (
            span for span in spans
            if span[2] <= logical_start and logical_end <= span[3]
        ),
        None,
    )
    if containing is not None:
        full_start, full_end, content_start, content_end = containing
        prefix = text[content_start:logical_start]
        selected = text[logical_start:logical_end]
        suffix = text[logical_end:content_end]
        wrapped_prefix, _prefix_start, _prefix_end = _wrap_nonspace(prefix, "**")
        wrapped_suffix, _suffix_start, _suffix_end = _wrap_nonspace(suffix, "**")
        replacement = wrapped_prefix + selected + wrapped_suffix
        updated = text[:full_start] + replacement + text[full_end:]
        new_start = full_start + len(wrapped_prefix)
        return updated, new_start, new_start + len(selected)

    relevant = [
        span for span in spans
        if span[2] < logical_end and logical_start < span[3]
    ]
    if not relevant:
        selected = text[logical_start:logical_end]
        wrapped, inner_start, inner_end = _wrap_nonspace(selected, "**")
        updated = text[:logical_start] + wrapped + text[logical_end:]
        return (
            updated,
            logical_start + inner_start,
            logical_start + inner_end,
        )

    region_start = min(logical_start, *(span[0] for span in relevant))
    region_end = max(logical_end, *(span[1] for span in relevant))
    marker_ranges = sorted(
        marker_range
        for full_start, full_end, content_start, content_end in relevant
        for marker_range in ((full_start, content_start), (content_end, full_end))
    )
    plain_parts = []
    cursor = region_start
    for marker_start, marker_end in marker_ranges:
        marker_start = max(marker_start, region_start)
        marker_end = min(marker_end, region_end)
        if marker_start > cursor:
            plain_parts.append(text[cursor:marker_start])
        cursor = max(cursor, marker_end)
    if cursor < region_end:
        plain_parts.append(text[cursor:region_end])
    plain = "".join(plain_parts)
    wrapped, inner_start, inner_end = _wrap_nonspace(plain, "**")
    updated = text[:region_start] + wrapped + text[region_end:]
    return updated, region_start + inner_start, region_start + inner_end


def toggle_inline_marker(text, start, end, marker):
    """Toggle an inline marker and return text plus the new selection range."""
    text = str(text or "")
    start, end = sorted((max(0, int(start)), max(0, int(end))))
    start = min(start, len(text))
    end = min(end, len(text))
    marker = str(marker or "")
    if not marker:
        return text, start, end

    if start == end:
        updated = text[:start] + marker + marker + text[end:]
        caret = start + len(marker)
        return updated, caret, caret

    if marker == "**":
        return _toggle_strong_marker(text, start, end)

    selected = text[start:end]
    selected_has_marker = selected.startswith(marker) and selected.endswith(marker)
    if marker == "*" and selected.startswith("**") and selected.endswith("**"):
        selected_has_marker = False
    if selected_has_marker and len(selected) >= len(marker) * 2:
        inner = selected[len(marker):-len(marker)]
        updated = text[:start] + inner + text[end:]
        return updated, start, start + len(inner)

    marker_length = len(marker)
    surrounded = (
        start >= marker_length
        and text[start - marker_length:start] == marker
        and text[end:end + marker_length] == marker
    )
    if marker == "*" and surrounded:
        surrounded = not (
            (start > marker_length and text[start - marker_length - 1] == "*")
            or (
                end + marker_length < len(text)
                and text[end + marker_length] == "*"
            )
        )
    if surrounded:
        updated = (
            text[:start - marker_length]
            + selected
            + text[end + marker_length:]
        )
        new_start = start - marker_length
        return updated, new_start, new_start + len(selected)

    updated = text[:start] + marker + selected + marker + text[end:]
    new_start = start + marker_length
    return updated, new_start, new_start + len(selected)


def set_heading_level(text, start, end, level):
    """Set ATX heading level for every line touched by the selection."""
    text = str(text or "")
    level = max(0, min(6, int(level)))
    start, end = sorted((max(0, int(start)), max(0, int(end))))
    start = min(start, len(text))
    end = min(end, len(text))

    line_start = text.rfind("\n", 0, start) + 1
    probe = max(start, end - 1) if end > start else start
    newline = text.find("\n", probe)
    line_end = len(text) if newline < 0 else newline
    region = text[line_start:line_end]

    output = []
    for line in region.splitlines(keepends=True) or [""]:
        ending_match = re.search(r"(\r?\n)$", line)
        ending = ending_match.group(1) if ending_match else ""
        body = line[:-len(ending)] if ending else line
        heading = re.match(r"^([ \t]{0,3})#{1,6}(?:[ \t]+|$)", body)
        if heading:
            indent = heading.group(1)
            content = body[heading.end():]
        else:
            indent_match = re.match(r"^[ \t]{0,3}", body)
            indent = indent_match.group(0)
            content = body[len(indent):]
        prefix = f"{'#' * level} " if level else ""
        output.append(indent + prefix + content + ending)

    replacement = "".join(output)
    updated = text[:line_start] + replacement + text[line_end:]
    return updated, line_start, line_start + len(replacement)


def heading_level_at(text, position):
    """Return the ATX heading level at a source position, or zero for body."""
    text = str(text or "")
    position = max(0, min(int(position), len(text)))
    line_start = text.rfind("\n", 0, position) + 1
    line_end = text.find("\n", position)
    if line_end < 0:
        line_end = len(text)
    match = re.match(r"^[ \t]{0,3}(#{1,6})(?:[ \t]+|$)", text[line_start:line_end])
    return len(match.group(1)) if match else 0
