"""One opt-in, volatile quote per owner session. No retrieval or chat history."""

import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

from . import archive, decisions
from .i18n import text as tx


def exact_message(item, quote):
    """The current user item must contain precisely the text assessed at start."""
    if item.get("type") not in (None, "message", "input_message"):
        return False
    content = item.get("content")
    if isinstance(content, list):
        if len(content) != 1 or not isinstance(content[0], dict):
            return False
        part = content[0]
        if part.get("type") not in ("input_text", "text") or set(part) != {
            "type",
            "text",
        }:
            return False
        content = part.get("text")
    return isinstance(content, str) and content.strip() == quote


@dataclass(frozen=True, repr=False)
class Suggestion:
    code: str
    generation: int
    epoch: int
    statement: decisions.Statement
    expires: float

    def valid(self, state):
        return (
            state.suggesting
            and time.monotonic() < self.expires
            and (state.generation, state.epoch) == (self.generation, self.epoch)
        )

    def visible(self, store):
        with store.connect() as db:
            db.execute("BEGIN")
            return self.valid(decisions.controls(db)) and not archive.seen(
                db, self.statement.quote
            )


class Inbox:
    """Isolate sessions and bound retention. Expire on access, never use timers."""

    def __init__(self):
        self._entries = OrderedDict()
        self._lock = Lock()

    def _expire(self):
        while (
            self._entries
            and next(iter(self._entries.values())).expires <= time.monotonic()
        ):
            self._entries.popitem(last=False)

    def discard(self, scope=None):
        with self._lock:
            if scope is None:
                self._entries.clear()
            else:
                self._entries.pop(scope, None)

    @staticmethod
    def prepare(store, plan):
        if (
            not plan.offer
            or store.member is not None
            or plan.draft
            or plan.clarify
            or plan.candidate
            or plan.statement
        ):
            return None
        entry = Suggestion(
            "s" + secrets.token_hex(4),
            plan.generation,
            plan.epoch,
            plan.offer,
            time.monotonic() + 1800,
        )
        return entry if entry.visible(store) else None

    def offer(self, scope, entry):
        with self._lock:
            self._expire()
            self._entries[scope] = entry
            self._entries.move_to_end(scope)
            if len(self._entries) > 32:
                self._entries.popitem(last=False)

    def current(self, store, scope, *, consume=None):
        if store.member is not None:
            return None
        with self._lock:
            self._expire()
            entry = self._entries.get(scope)
            if entry is None or (consume is not None and entry.code != consume):
                return None
        valid = entry.visible(store)
        with self._lock:
            if self._entries.get(scope) is not entry:
                return None
            if not valid or consume is not None:
                self._entries.pop(scope)
            return entry if valid else None


@dataclass(frozen=True, repr=False)
class Review:
    inbox: Inbox
    scope: tuple

    def notice(self, store):
        if not self.inbox.current(store, self.scope):
            return ""
        return tx(
            "\nUnsaved session suggestion · /memo pending",
            "\n本会话有未保存的候选 · /memo pending",
        )

    def reset_if_inactive(self, store):
        if store.member is None:
            with store.connect() as db:
                if not decisions.controls(db).suggesting:
                    self.inbox.discard()

    def lines(self, store):
        entry = self.inbox.current(store, self.scope)
        if entry is None:
            return []
        return [
            tx(
                "Session only · unsaved owner quote · expires within 30 min",
                "仅当前会话 · 待核对的本人原话，尚未入库，最多保留 30 分钟",
            ),
            f"{entry.code} · {entry.statement.quote}",
            f"/memo accept {entry.code} · /memo reject {entry.code}",
        ]

    def resolve(self, store, code, accept):
        entry = self.inbox.current(store, self.scope, consume=code)
        if entry and not accept:
            return tx("Session suggestion dismissed.", "已丢弃本次会话候选。")
        if entry:
            key = store.archive_entry(confirmed=entry)
            if key:
                return tx(f"Quote saved as d{key}.", f"原话已存为 d{key}。")
        return tx(
            "No matching active suggestion. Check /memo pending.",
            "没有匹配的有效会话候选。请查看 /memo pending。",
        )
