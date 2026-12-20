"""One private SQLite database. Existing 2.1 notes and usage tables stay readable."""

import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .facts import SECRET, Fact, extract, normalize
from .graph import MAX_BYTES, rank, render
from .usage import Usage

__all__ = ["MAX_BYTES", "Store"]

MAX_ROWS = 512
MAX_PENDING = 32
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
CREATE TABLE IF NOT EXISTS facts (
 name TEXT PRIMARY KEY, subject TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
 parent TEXT NOT NULL, child TEXT NOT NULL, PRIMARY KEY(parent,child),
 CHECK(parent<>child)
);
CREATE TABLE IF NOT EXISTS legacy_labels (
 name TEXT NOT NULL, label TEXT NOT NULL, scoped INTEGER NOT NULL, PRIMARY KEY(name,label)
);
CREATE TABLE IF NOT EXISTS previous (
 name TEXT PRIMARY KEY, terms TEXT NOT NULL, body TEXT NOT NULL, priority INTEGER NOT NULL,
 subject TEXT, field TEXT, value TEXT
);
CREATE TABLE IF NOT EXISTS pending (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, expected INTEGER NOT NULL,
 subject TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
 day TEXT PRIMARY KEY, submissions INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), learning INTEGER NOT NULL,
 generation INTEGER NOT NULL, epoch INTEGER NOT NULL
);
INSERT OR IGNORE INTO preferences VALUES(1,1,0,0);
"""
SELECT = """SELECT n.*, f.subject, f.field, f.value
            FROM notes n LEFT JOIN facts f ON n.name=f.name"""


@dataclass(frozen=True)
class Plan:
    generation: int
    epoch: int
    ids: tuple
    candidate: Fact | None
    expected: int | None


def _validate(name, terms, body, priority):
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
            not s.isprintable() or SECRET.search(normalize(s))
            for s in [name, body, *terms]
        )
    ):
        raise ValueError("备忘必须是单行短文本，禁止保存凭据或控制字符")
    return json.dumps(terms, ensure_ascii=False), body


def _advance(db, *, revoke=False):
    # Invalidate old recall snapshots on every edit. Only a forget/opt-out
    # cancels unrelated writes. Each fact also has its own revision check.
    db.execute(
        "UPDATE preferences SET generation=generation+1,epoch=epoch+? WHERE singleton=1",
        (int(revoke),),
    )


def _current(db, name):
    return db.execute(SELECT + " WHERE n.name=?", (name,)).fetchone()


def _write(db, name, terms, body, priority, expected, fact=None):
    encoded, body = _validate(name, terms, body, priority)
    old = _current(db, name)
    if old and (old["terms"], old["body"], old["priority"]) == (
        encoded,
        body,
        priority,
    ):
        if expected is None or expected == old["id"]:
            return old["id"]
    if (old["id"] if old else None) != expected:
        raise ValueError(
            "版本冲突，请先用 /memo list 核对，再用 /memo replace 指定版本"
        )
    if not old and db.execute("SELECT count(*) FROM notes").fetchone()[0] >= MAX_ROWS:
        raise ValueError("备忘已满，请先清理过期条目")
    if old:
        db.execute(
            "INSERT OR REPLACE INTO previous VALUES(?,?,?,?,?,?,?)",
            (
                name,
                *(
                    old[k]
                    for k in ("terms", "body", "priority", "subject", "field", "value")
                ),
            ),
        )
    db.execute("DELETE FROM pending WHERE name=?", (name,))
    db.execute("DELETE FROM facts WHERE name=?", (name,))
    revision = db.execute(
        "INSERT OR REPLACE INTO notes(name,terms,body,priority) VALUES(?,?,?,?)",
        (name, encoded, body, priority),
    ).lastrowid
    meta = (fact.subject, fact.field, fact.value) if fact else (None, None, None)
    if fact:
        db.execute("INSERT INTO facts VALUES(?,?,?,?)", (name, *meta))
    check = _current(db, name)
    if not check or tuple(check) != (revision, name, encoded, body, priority, *meta):
        raise RuntimeError("写入回读失败，已回滚")
    _advance(db)
    return revision


def _as_fact(row):
    if row["field"]:
        return Fact(row["subject"], row["field"], row["value"])
    return None


def _propose(db, fact, revision):
    _validate(fact.key, fact.terms, fact.body, 1)
    if db.execute("SELECT count(*) FROM pending").fetchone()[0] >= MAX_PENDING:
        raise ValueError("待核对的备忘已满")
    db.execute(
        "INSERT OR REPLACE INTO pending(name,expected,subject,field,value) VALUES(?,?,?,?,?)",
        (fact.key, revision, fact.subject, fact.field, fact.value),
    )


class Store(Usage):
    def __init__(self, home):
        self.path = Path(home) / "plugin-data" / "memory_lite" / "private.sqlite3"
        self._opened = False

    @contextmanager
    def connect(self, *, write=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0.25)
        try:
            db.row_factory = sqlite3.Row
            if not self._opened:
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
                self._opened = True
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def put(self, name, terms, body, priority=1, *, replace=None):
        with self.connect(write=True) as db:
            return _write(db, name, terms, body, priority, replace)

    def undo(self, name, revision):
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM previous WHERE name=?", (name,)).fetchone()
            if not row:
                raise ValueError("没有可恢复的上一版")
            return _write(
                db,
                name,
                json.loads(row["terms"]),
                row["body"],
                row["priority"],
                revision,
                _as_fact(row),
            )

    def forget(self, name, revision):
        with self.connect(write=True) as db:
            if not db.execute(
                "DELETE FROM notes WHERE name=? AND id=?", (name, revision)
            ).rowcount:
                raise ValueError("没有匹配的记录或版本已变更")
            for table in ("facts", "pending", "previous", "legacy_labels"):
                db.execute(f"DELETE FROM {table} WHERE name=?", (name,))
            db.execute("DELETE FROM links WHERE parent=? OR child=?", (name, name))
            _advance(db, revoke=True)

    def notes(self):
        if not self.path.is_file():
            return []
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(SELECT + " ORDER BY n.id DESC LIMIT ?", (MAX_ROWS,))
            ]

    def _lookup(self, query, *, recent=(), training=False):
        candidate = extract(query) if training else None
        with self.connect() as db:
            db.execute("BEGIN")
            learning, generation, epoch = db.execute(
                "SELECT learning,generation,epoch FROM preferences"
            ).fetchone()
            rows = db.execute(SELECT + " LIMIT ?", (MAX_ROWS,)).fetchall()
            links = db.execute("SELECT parent,child FROM links").fetchall()
            labels = db.execute(
                "SELECT name,label,scoped FROM legacy_labels"
            ).fetchall()
        expected = None
        if not learning:
            candidate = None
        if candidate:
            old = next((row for row in rows if row["name"] == candidate.key), None)
            if old:
                expected = old["id"]
                if not old["field"] or normalize(old["value"]) == normalize(
                    candidate.value
                ):
                    candidate = None
        ranked = rank(
            rows,
            links,
            query,
            labels=labels,
            exclude=candidate.key if candidate else None,
        )
        ids, context = render(ranked, recent, compact=training)
        return Plan(generation, epoch, ids, candidate, expected), context

    def recall(self, query, history=()):
        """Diagnostic /memo find. The runtime uses a plan and never stamps api_content."""
        recent = []
        for msg in (history or [])[-16:]:
            if isinstance(msg, dict) and msg.get("role") == "user":
                wire = msg.get("api_content") or msg.get("content")
                if isinstance(wire, str):
                    recent.append(wire)
        return self._lookup(query, recent=recent)[1]

    def plan(self, query):
        return self._lookup(query, training=True)[0]

    def context(self, plan):
        if not plan or not plan.ids:
            return None
        with self.connect() as db:
            db.execute("BEGIN")
            if (
                db.execute("SELECT generation FROM preferences").fetchone()[0]
                != plan.generation
            ):
                return None
            rows = [
                db.execute("SELECT * FROM notes WHERE id=?", (key,)).fetchone()
                for key in plan.ids
            ]
            return render(rows, compact=True)[1] if all(rows) else None

    def learning(self, enabled=None):
        with self.connect(write=enabled is not None) as db:
            if enabled is not None:
                db.execute("UPDATE preferences SET learning=?", (int(enabled),))
                if not enabled:
                    db.execute("DELETE FROM pending")
                _advance(db, revoke=True)
            return bool(db.execute("SELECT learning FROM preferences").fetchone()[0])

    def learn(self, text):
        """Offline equivalent of a successful, authorized turn."""
        return self.commit(self.plan(text))

    def commit(self, plan):
        if not plan or not plan.candidate:
            return None
        fact = plan.candidate
        with self.connect(write=True) as db:
            enabled, epoch = db.execute(
                "SELECT learning,epoch FROM preferences"
            ).fetchone()
            if not enabled or epoch != plan.epoch:
                return None
            old = _current(db, fact.key)
            if (old["id"] if old else None) != plan.expected or (
                old and not old["field"]
            ):
                return None
            if old and (
                not fact.replace
                or (
                    fact.previous
                    and normalize(fact.previous) != normalize(old["value"])
                )
            ):
                _propose(db, fact, plan.expected)
                return None
            return _write(db, fact.key, fact.terms, fact.body, 1, plan.expected, fact)

    def reserve_review(self, plan):
        """One slot per host submission, including errors. Shared across processes."""
        with self.connect(write=True) as db:
            if not db.execute(
                "SELECT 1 FROM preferences WHERE learning=1 AND epoch=?", (plan.epoch,)
            ).fetchone():
                return False
            if db.execute("SELECT count(*) FROM pending").fetchone()[0] >= MAX_PENDING:
                return False
            return (
                db.execute(
                    "INSERT INTO reviews VALUES(date('now'),1) ON CONFLICT(day) DO UPDATE "
                    "SET submissions=submissions+1 WHERE submissions<3"
                ).rowcount
                == 1
            )

    def propose(self, plan, fact):
        with self.connect(write=True) as db:
            if not db.execute(
                "SELECT 1 FROM preferences WHERE learning=1 AND epoch=?", (plan.epoch,)
            ).fetchone():
                return
            old = _current(db, fact.key)
            if old and (not old["field"] or old["value"] == fact.value):
                return
            _propose(db, fact, old["id"] if old else 0)

    def pending(self):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT p.*,n.body AS current FROM pending p LEFT JOIN notes n ON p.expected=n.id WHERE p.expected=0 OR n.name=p.name ORDER BY p.id"
                )
            ]

    def decide(self, proposal_id, accept):
        with self.connect(write=True) as db:
            row = db.execute(
                "SELECT * FROM pending WHERE id=?", (proposal_id,)
            ).fetchone()
            if not row:
                raise ValueError("建议已失效")
            db.execute("DELETE FROM pending WHERE id=?", (proposal_id,))
            if accept:
                fact = _as_fact(row)
                return _write(
                    db,
                    fact.key,
                    fact.terms,
                    fact.body,
                    1,
                    row["expected"] or None,
                    fact,
                )
