"""State coordinator for one-way, user-owned scroll synchronization."""

from __future__ import annotations

import time


class ScrollSyncCoordinator:
    def __init__(self, user_event_window=0.2):
        self.user_event_window = float(user_event_window)
        self.master = None
        self._last_user_event = 0.0
        self._restore_versions = {}

    def mark_user_scroll(self, source, now=None):
        self.master = source
        self._last_user_event = time.monotonic() if now is None else float(now)

    def accepts_user_change(self, source, slider_down=False, now=None):
        if source is not self.master:
            return False
        if slider_down:
            return True
        current = time.monotonic() if now is None else float(now)
        return current - self._last_user_event <= self.user_event_window

    def choose_master(self, candidates, default=None):
        return self.master if self.master in candidates else default

    def next_restore_version(self, editor):
        key = id(editor)
        version = self._restore_versions.get(key, 0) + 1
        self._restore_versions[key] = version
        return version

    def is_current_restore(self, editor, version):
        return self._restore_versions.get(id(editor), 0) == int(version)
