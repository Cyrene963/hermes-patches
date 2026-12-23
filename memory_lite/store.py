"""Transactional writes to one principal's private SQLite database."""

import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import archive, decisions, i18n, persona, semantic, sharing
from .facts import SECRET, Fact, normalize
from .graph import MAX_BYTES
from .retrieval import MAX_ROWS, Plan, Retrieval
from .usage import Usage

__all__ = ["MAX_BYTES", "MAX_ROWS", "Plan", "Store"]

MAX_PENDING = 32
KEY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,39}")
SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS automatic_pause(
 id INTEGER PRIMARY KEY CHECK(id=1)
);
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
    + persona.SCHEMA
    + semantic.SCHEMA
    + sharing.SCHEMA
    + decisions.SCHEMA
    + archive.SCHEMA
    + decisions.TRIGGERS
    + i18n.SCHEMA
)
SELECT = """SELECT n.*, f.subject, f.field, f.value
            FROM notes n LEFT JOIN facts f ON n.name=f.name"""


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


def _write(db, name, terms, body, priority, expected, fact=None, *, origin="手工"):
    encoded, body = _validate(name, terms, body, priority)
    old = _current(db, name)
    # A renewed work checkpoint needs a fresh timestamp even for the same text.
    if (
        old
        and (old["terms"], old["body"], old["priority"]) == (encoded, body, priority)
        and (expected is None or expected == old["id"])
        and (not fact or fact.field not in persona.VOLATILE)
    ):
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
    db.execute("INSERT INTO observations VALUES(?,?,unixepoch())", (revision, origin))
    check = _current(db, name)
    if not check or tuple(check) != (revision, name, encoded, body, priority, *meta):
        raise RuntimeError("写入回读失败，已回滚")
    if fact and fact.field in {"决策", "别名"}:
        _patterns(db, fact)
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
    return db.execute(
        "INSERT OR REPLACE INTO pending(name,expected,subject,field,value) VALUES(?,?,?,?,?)",
        (fact.key, revision, fact.subject, fact.field, fact.value),
    ).lastrowid


def _patterns(db, fact):
    # A different new choice, changed example or alias can invalidate consensus.
    # Never replace a specific preference or an explicit user suggestion.
    if fact.field == "决策" and not fact.value.startswith(("我选", "我最终选")):
        return
    db.execute(
        "DELETE FROM pending WHERE id IN (SELECT suggestion FROM suggestion_sources)"
    )
    if (
        fact.field == "别名"
        or not db.execute("SELECT learning FROM preferences").fetchone()[0]
    ):
        return
    if db.execute("SELECT count(*) FROM pending").fetchone()[0] >= MAX_PENDING:
        return
    suggestion = persona.suggest_priority(db)
    if suggestion:
        inferred, revisions = suggestion
        if (
            _current(db, inferred.key)
            or db.execute(
                "SELECT 1 FROM pending WHERE name=?", (inferred.key,)
            ).fetchone()
        ):
            return
        key = _propose(db, inferred, 0)
        db.executemany(
            "INSERT INTO suggestion_sources VALUES(?,?)", [(key, r) for r in revisions]
        )


class Store(Usage, Retrieval, sharing.Publisher):
    def __init__(
        self,
        home,
        *,
        member=None,
        publisher=None,
        readers=None,
        encoder=None,
        assessor=None,
        language="zh",
    ):
        base = Path(home) / "plugin-data" / "memory_lite"
        if member is not None:
            if not re.fullmatch(r"[a-f0-9]{64}", member):
                raise ValueError("无效的成员标识")
            base = base / "members" / member
        self.path = base / "private.sqlite3"
        self.member = member
        self.language = i18n.default_language(language)
        self.publisher = publisher
        self.readers = readers or {}
        self.encoder = encoder
        self.assessor = assessor if member is None else None
        self._opened = self._maintenance = False

    @contextmanager
    def connect(self, *, write=False, maintenance=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15 if maintenance else 0.25)
        try:
            db.row_factory = sqlite3.Row
            if maintenance and not self._maintenance:
                # A read of a large archive may take seconds. Enable concurrent
                # readers for offline builds on the dedicated local profile.
                db.execute("PRAGMA journal_mode=WAL").fetchone()
                self._maintenance = True
            # SQLite's INSERT OR REPLACE fires delete triggers only in this mode.
            db.execute("PRAGMA recursive_triggers=ON")
            if not self._opened:
                known = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive_excerpts'"
                ).fetchone()
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                if not known:
                    archive.backfill_excerpts(db)
                db.commit()
                self._opened = True
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @semantic.indexed
    def put(self, name, terms, body, priority=1, *, replace=None):
        with self.connect(write=True) as db:
            return _write(db, name, terms, body, priority, replace)

    @semantic.indexed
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
                origin="恢复",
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

    def learning(self, enabled=None):
        with self.connect(write=enabled is not None) as db:
            if enabled is not None:
                db.execute("UPDATE preferences SET learning=?", (int(enabled),))
                if not enabled:
                    db.execute("DELETE FROM pending")
                    db.execute("DELETE FROM proposals")
                _advance(db, revoke=True)
            return bool(db.execute("SELECT learning FROM preferences").fetchone()[0])

    def pause(self, enabled):
        """Disable automatic reads and learning for this principal without losing settings."""
        with self.connect(write=True) as db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO automatic_pause VALUES(1)")
            else:
                db.execute("DELETE FROM automatic_pause")
            _advance(db, revoke=True)

    def learn(self, text):
        """Offline equivalent of a successful, authorized turn."""
        return self.commit(self.plan(text))

    def commit(self, plan):
        if not plan:
            return None
        if plan.statement is not None:
            if self.member is not None:
                return None
            with self.connect(write=True) as db:
                valid = db.execute(
                    "SELECT 1 FROM preferences WHERE learning=1 AND epoch=? AND generation=?",
                    (plan.epoch, plan.generation),
                ).fetchone()
                if not valid:
                    return None
                key = decisions.record(db, plan.statement)
                if key:
                    _advance(db)
            self._index_document(key)
            return key
        if not plan.changes:
            return None
        return self._commit_notes(plan)

    def _index_document(self, key):
        if isinstance(key, int) and self.encoder:
            try:
                archive.index(self, only=key)
            except (RuntimeError, sqlite3.Error, OSError, ValueError):
                pass  # Keep the primary record and FTS. Maintenance can resume indexing.

    def archive_entry(
        self, *, text=None, proposal=None, accept=False, case=None, confirmed=None
    ):
        if self.member is not None:
            raise ValueError("仅限本人私有档案")
        if sum(x is not None for x in (text, proposal, case, confirmed)) != 1:
            raise ValueError("需要本人的一段原话")
        with self.connect(write=True) as db:
            if case is not None:
                # A manual entry is the owner's own assertion. Replacing an
                # existing record still requires the separate review action.
                key = decisions.record(db, case, approved=case.kind != "correction")
            elif text is not None or confirmed is not None:
                day = decisions.today()
                if confirmed is not None:
                    # Recheck revocation and expiry under the same lock as /memo save.
                    if not confirmed.valid(decisions.controls(db)):
                        return None
                    text = confirmed.statement.quote
                    day = confirmed.statement.effective
                doc = archive.spoken(text, day)
                key = (
                    None
                    if archive.seen(db, doc.original)
                    else archive.remember(db, doc)
                )
            else:
                key = decisions.resolve(db, proposal, accept)
            if key or proposal is not None:
                _advance(db, revoke=True)
        self._index_document(key)
        return key

    @semantic.indexed
    def _commit_notes(self, plan):
        with self.connect(write=True) as db:
            enabled, epoch = db.execute(
                "SELECT learning,epoch FROM preferences"
            ).fetchone()
            if not enabled or epoch != plan.epoch:
                return None
            # Check the entire statement first. A stale edit must never advance
            # only one half of a two-field checkpoint.
            conflicts = []
            for fact, expected in plan.changes:
                old = _current(db, fact.key)
                if (old["id"] if old else None) != expected or (
                    old and not old["field"]
                ):
                    return None
                if (
                    fact.review_only
                    or old
                    and (
                        not fact.replace
                        or (
                            fact.previous
                            and normalize(fact.previous) != normalize(old["value"])
                        )
                    )
                ):
                    conflicts.append((fact, expected))
            if conflicts:
                for fact, expected in plan.changes:
                    _propose(db, fact, expected or 0)
                return None
            if plan.closed:
                name, revision = plan.closed
                if not db.execute(
                    "DELETE FROM notes WHERE name=? AND id=?", (name, revision)
                ).rowcount:
                    return None
                for table in ("facts", "pending", "previous", "legacy_labels"):
                    db.execute(f"DELETE FROM {table} WHERE name=?", (name,))
                db.execute("DELETE FROM links WHERE parent=? OR child=?", (name, name))
                _advance(db, revoke=True)
            last = None
            for fact, expected in plan.changes:
                last = _write(
                    db,
                    fact.key,
                    fact.terms,
                    fact.body,
                    1,
                    expected,
                    fact,
                    origin="本人陈述",
                )
            return last

    def reserve_review(self, plan):
        """One slot per host submission, including errors. Shared across processes."""
        with self.connect(write=True) as db:
            # One provider budget per turn. When the owner selects deep memory
            # it replaces the legacy classifier, even on skips and timeouts.
            state = decisions.controls(db)
            if (
                self.member is not None
                or not state.local_writer
                or (state.epoch, state.generation) != (plan.epoch, plan.generation)
            ):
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
                    """SELECT p.*,n.body AS current,
                        (SELECT count(*) FROM suggestion_sources WHERE suggestion=p.id) AS sources
                        FROM pending p LEFT JOIN notes n ON p.expected=n.id
                        WHERE p.expected=0 OR n.name=p.name ORDER BY p.id"""
                )
            ]

    @semantic.indexed
    def decide(self, proposal_id, accept):
        with self.connect(write=True) as db:
            row = db.execute(
                "SELECT * FROM pending WHERE id=?", (proposal_id,)
            ).fetchone()
            if not row:
                raise ValueError("建议已失效")
            if (
                accept
                and db.execute(
                    "SELECT 1 FROM suggestion_sources WHERE suggestion=?",
                    (proposal_id,),
                ).fetchone()
            ):
                inference = persona.suggest_priority(db)
                if not inference or inference[0].value != row["value"]:
                    raise ValueError("判断依据已过期，请拒绝该建议")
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
                    origin="本人确认",
                )
