"""Geometry-only OCR bbox hit testing helpers."""

from __future__ import annotations


def _center_distance(x, y, bbox):
    bx, by, width, height = bbox
    width = max(float(width), 1e-6)
    height = max(float(height), 1e-6)
    return (
        ((float(x) - (bx + width / 2)) / width) ** 2
        + ((float(y) - (by + height / 2)) / height) ** 2
    )


def _horizontal_distance(x, bbox):
    bx, _by, width, _height = bbox
    if x < bx:
        return bx - x
    if x > bx + width:
        return x - (bx + width)
    return 0.0


def select_ocr_bbox_target(targets, x, y):
    """Return ``(block_index, local_offset)`` for a scene click."""
    matches = []
    for target in targets or ():
        priority, area, block_index, local_offset, bbox = target
        bx, by, width, height = bbox
        if bx <= x <= bx + width and by <= y <= by + height:
            matches.append(target)
    if not matches:
        return None

    selected = min(
        matches,
        key=lambda target: (
            target[0],
            _center_distance(x, y, target[4]),
            target[1],
        ),
    )
    priority, _area, block_index, local_offset, selected_bbox = selected

    # A line/block hit should use the nearest fine-grained item on that same
    # visual line. Returning the line start makes repeated words map backward.
    if priority >= 2:
        _sx, sy, _sw, sh = selected_bbox
        fine_targets = []
        for target in targets or ():
            fine_priority, _fine_area, fine_block, _offset, bbox = target
            if fine_priority > 1 or fine_block != block_index:
                continue
            _bx, by, _bw, bh = bbox
            center_y = by + bh / 2
            if sy <= center_y <= sy + sh:
                fine_targets.append(target)
        if fine_targets:
            selected = min(
                fine_targets,
                key=lambda target: (
                    _horizontal_distance(x, target[4]),
                    _center_distance(x, y, target[4]),
                    target[1],
                ),
            )
            block_index = selected[2]
            local_offset = selected[3]

    return int(block_index), int(local_offset)
