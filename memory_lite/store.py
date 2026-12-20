"""Bounded per-profile store. No network, model client or background threads."""

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

MAX_BYTES = 640
MAX_HITS = 3
MAX_ROWS = 512
HEADER = "[本地备忘，仅作参考，以当前要求为准]"
SECRET = re.compile(
    r"(?i)(?:[0-9]{6,15}:[a-z0-9_-]{30,})|(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{6,}|(?:token|password|secret|api[ _-]?key|密钥|密码)\s*[:=：]|bearer\s+\S+|-----BEGIN .*PRIVATE KEY"
)
KEY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,39}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
 terms TEXT NOT NULL, body TEXT NOT NULL, priority INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
 day TEXT, kind TEXT, model TEXT, calls INTEGER, missing INTEGER, input INTEGER,
 cached INTEGER, output INTEGER, PRIMARY KEY(day,kind,model)
);
"""


def normalize(s):
    return unicodedata.normalize("NFKC", s).casefold().strip()


def matches(term, text):
    if term.isascii():
        return bool(
            re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text)
        )
    return term in text


class Store:
    def __init__(self, home):
        self.path = Path(home) / "plugin-data" / "memory_lite" / "private.sqlite3"

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0.25)
        try:
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def put(self, name, terms, body, priority=1, *, replace=None):
        """A stale revision may never clobber a newer value."""
        body = body.strip()
        terms = sorted({normalize(t) for t in terms})
        if not KEY.fullmatch(name) or priority not in (0, 1, 2):
            raise ValueError("无效的名称或优先级")
        if not 1 <= len(terms) <= 8 or any(not 2 <= len(t) <= 48 for t in terms):
            raise ValueError("需要 1 到 8 个触发词，每个 2 到 48 个字符")
        if (
            not body
            or len(body.encode()) > 384
            or any(
                not s.isprintable() or SECRET.search(s) for s in [name, body, *terms]
            )
        ):
            raise ValueError("备忘必须是单行短文本，禁止保存凭据或控制字符")
        encoded = json.dumps(terms, ensure_ascii=False)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM notes WHERE name=?", (name,)).fetchone()
            if old and (old["terms"], old["body"], old["priority"]) == (
                encoded,
                body,
                priority,
            ):
                return old["id"]
            if (old["id"] if old else None) != replace:
                raise ValueError(
                    "版本冲突，请先用 /memo list 核对，再用 /memo replace 指定版本"
                )
            if (
                not old
                and db.execute("SELECT count(*) FROM notes").fetchone()[0] >= MAX_ROWS
            ):
                raise ValueError("备忘已满，请先清理过期条目")
            rowid = db.execute(
                "INSERT OR REPLACE INTO notes(name,terms,body,priority) VALUES(?,?,?,?)",
                (name, encoded, body, priority),
            ).lastrowid
            check = db.execute(
                "SELECT name,terms,body,priority FROM notes WHERE id=?", (rowid,)
            ).fetchone()
            if not check or tuple(check) != (name, encoded, body, priority):
                raise RuntimeError("写入回读失败，已回滚")
            return rowid

    def forget(self, name, revision):
        with self.connect() as db:
            if not db.execute(
                "DELETE FROM notes WHERE name=? AND id=?", (name, revision)
            ).rowcount:
                raise ValueError("没有匹配的记录或版本已变更")

    def notes(self):
        if not self.path.is_file():
            return []
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM notes ORDER BY id DESC LIMIT ?", (MAX_ROWS,)
                )
            ]

    def recall(self, query, history=()):
        if not isinstance(query, str) or not query.strip():
            return None
        text = normalize(query[:8192])
        # On resume Hermes replays api_content (with injected notes) in place
        # of the clean user-visible content. Compare against what the model sees.
        recent = []
        for message in (history or [])[-16:]:
            if not isinstance(message, dict) or message.get("role") != "user":
                continue
            wire = message.get("api_content")
            if not isinstance(wire, str) or not wire:
                wire = message.get("content")
            if isinstance(wire, str):
                recent.append(wire)
        candidates = []
        for row in self.notes():
            terms = [t for t in json.loads(row["terms"]) if matches(t, text)]
            if not terms:
                continue
            line = f"[{row['name']}@{row['id']}] {row['body']}"
            if any(line in msg for msg in recent):
                continue
            candidates.append(
                (
                    row["priority"],
                    len(terms),
                    max(map(len, terms)),
                    row["id"],
                    line,
                    row["body"],
                )
            )
        lines, seen = [HEADER], set()
        for *_, line, body in sorted(candidates, reverse=True):
            if body in seen or len("\n".join(lines + [line]).encode()) > MAX_BYTES:
                continue
            lines.append(line)
            seen.add(body)
            if len(seen) >= MAX_HITS:
                break
        return "\n".join(lines) if seen else None

    def meter(self, kind, model, usage):
        # Keep fixed dimensions only. Never persist prompts, session IDs or arbitrary labels.
        model = model if model in ("gpt-6.2-sol", "gpt-6.3-astra") else "other"
        u = usage if isinstance(usage, dict) else {}

        def count(k):
            n = u.get(k)
            return n if type(n) is int and 0 <= n < 10**12 else 0

        cached = count("cache_read_tokens")
        inp = (
            count("prompt_tokens")
            if "prompt_tokens" in u
            else count("input_tokens") + cached + count("cache_write_tokens")
        )
        known = any(
            k in u
            for k in (
                "prompt_tokens",
                "input_tokens",
                "output_tokens",
                "completion_tokens",
            )
        )
        with self.connect() as db:
            db.execute(
                """INSERT INTO usage VALUES(date('now'),?,?,1,?,?,?,?)
                ON CONFLICT(day,kind,model) DO UPDATE SET calls=calls+1,missing=missing+excluded.missing,
                input=input+excluded.input,cached=cached+excluded.cached,output=output+excluded.output""",
                (
                    kind,
                    model,
                    int(not known),
                    inp,
                    cached,
                    count("output_tokens") or count("completion_tokens"),
                ),
            )

    def report(self):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute("SELECT * FROM usage ORDER BY day DESC,kind,model")
            ]
