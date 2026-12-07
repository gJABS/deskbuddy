"""Sessions live in memory: run one process on one instance."""

from __future__ import annotations

import threading
import time

from . import config
from .app import DeskBuddy
from .judge import Laya

IDLE_S = 600.0  # a session with no requests for this long is dropped


class Busy(RuntimeError):
    pass


class Hub:
    def __init__(self, laya: Laya | None = None, max_users: int = 20, clock=time.monotonic):
        # shared: it holds nothing about a user
        self.laya = laya or Laya(config.OLLAMA_HOST, config.MODEL)
        self.max_users = max_users
        self._clock = clock
        self._lock = threading.Lock()
        self._buddies: dict[str, DeskBuddy] = {}
        self._seen: dict[str, float] = {}

    def get(self, session_id: str) -> DeskBuddy:
        now = self._clock()
        with self._lock:
            buddy = self._buddies.get(session_id)
            if buddy is None:
                self._make_room(now)
                buddy = DeskBuddy(self.laya, config.user_dir(session_id))
                buddy.start()
                self._buddies[session_id] = buddy
            self._seen[session_id] = now
            return buddy

    def participant(self, pid: str) -> list[DeskBuddy]:
        """Camera running first, then most recent."""
        with self._lock:
            found = [sid for sid, buddy in self._buddies.items() if buddy.study.participant == pid]
            found.sort(key=lambda sid: (self._buddies[sid].feed.connected(), self._seen[sid]), reverse=True)
            return [self._buddies[sid] for sid in found]

    def stop(self) -> None:
        with self._lock:
            for session_id in list(self._buddies):
                self._drop(session_id)

    def _make_room(self, now: float) -> None:
        for session_id, seen in list(self._seen.items()):
            if now - seen > IDLE_S:
                self._drop(session_id)
        if len(self._buddies) < self.max_users:
            return
        # make room by dropping a session without a camera
        no_camera = [sid for sid, buddy in self._buddies.items() if not buddy.feed.connected()]
        if not no_camera:
            raise Busy("Desk Buddy is full right now. This page will connect when someone leaves.")
        self._drop(min(no_camera, key=self._seen.__getitem__))

    def _drop(self, session_id: str) -> None:
        self._buddies.pop(session_id).stop()
        del self._seen[session_id]
