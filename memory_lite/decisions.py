"""The model can select an owner's words. It cannot invent a record or replace one."""

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions(
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, parent INTEGER, learned TEXT, ended TEXT, end_known TEXT
);
CREATE INDEX IF NOT EXISTS decision_parent ON decisions(parent);
CREATE TABLE IF NOT EXISTS proposals(
 id INTEGER PRIMARY KEY AUTOINCREMENT, candidate TEXT NOT NULL UNIQUE, parent INTEGER
);
CREATE TABLE IF NOT EXISTS depth(
 id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL, daily INTEGER NOT NULL
);
INSERT OR IGNORE INTO depth VALUES(1,'read',16);
CREATE TABLE IF NOT EXISTS assessments(
 day TEXT PRIMARY KEY, calls INTEGER NOT NULL
);
"""
# Dropping a source revokes all dependent outcomes. An explicitly accepted
# correction is independent, so removing it never silently reinstates an old rule.
TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS expire_decisions AFTER DELETE ON documents BEGIN
  DELETE FROM proposals WHERE parent=old.id;
  DELETE FROM documents WHERE id IN (SELECT id FROM decisions WHERE parent=old.id);
  DELETE FROM decisions WHERE id=old.id;
END;
"""
KINDS = (
    "fact",
    "episode",
    "criterion",
    "choice",
    "outcome",
    "counterexample",
    "advice",
    "correction",
)
# A link always points directly at a decision or criterion. No recursive inference.
PARENTS = {"outcome": {"choice"}, "counterexample": {"choice", "criterion"}}


def today():
    return datetime.now(UTC).date().isoformat()


def valid_day(day):
    if not isinstance(day, str):
        return False
    try:
        return date.fromisoformat(day).isoformat() == day and day <= today()
    except ValueError:
        return False


@dataclass(frozen=True)
class Statement:
    kind: str
    quote: str = field(repr=False)
    effective: str
    parent: int | None = None
    complete: bool = False

    def dump(self):
        return json.dumps(
            [self.kind, self.quote, self.effective, self.parent], ensure_ascii=False
        )


def settings(db):
    return tuple(db.execute("SELECT mode,daily FROM depth WHERE id=1").fetchone())


def usage(db):
    row = db.execute("SELECT calls FROM assessments WHERE day=?", (today(),)).fetchone()
    return row[0] if row else 0


def reserve(store, generation):
    """Count attempts, including timeouts. Never keep a lock across inference."""
    with store.connect(write=True) as db:
        mode, cap = settings(db)
        if (
            mode not in ("on", "auto")
            or usage(db) >= cap
            or generation
            != db.execute("SELECT generation FROM preferences").fetchone()[0]
        ):
            return False
        db.execute(
            """INSERT INTO assessments VALUES(?,1)
               ON CONFLICT(day) DO UPDATE SET calls=calls+1""",
            (today(),),
        )
        return True


def propose(db, s):
    if db.execute("SELECT count(*) FROM proposals").fetchone()[0] >= 32:
        return None
    row = db.execute(
        "INSERT OR IGNORE INTO proposals(candidate,parent) VALUES(?,?)",
        (s.dump(), s.parent),
    )
    return f"p{row.lastrowid}" if row.rowcount else None


def record(db, s, *, approved=False):
    from . import archive

    if s.kind not in KINDS or not valid_day(s.effective):
        raise ValueError("资料种类或日期无效")
    doc = archive.spoken(s.quote, s.effective)
    if (s.kind in {"outcome", "correction"} and s.parent is None) or (
        s.parent is not None and s.kind not in {*PARENTS, "correction"}
    ):
        return None
    if s.parent is not None:
        row = db.execute(
            """SELECT d.dated,x.kind FROM documents d LEFT JOIN decisions x ON x.id=d.id
               WHERE d.id=? AND d.speaker='owner' AND x.ended IS NULL""",
            (s.parent,),
        ).fetchone()
        if not row or (row["dated"] and row["dated"] > s.effective):
            return None
        if s.kind in PARENTS and row["kind"] not in PARENTS[s.kind]:
            return None
    if archive.seen(db, doc):
        return None
    mode, _ = settings(db)
    if not approved and (
        mode != "auto"
        or s.kind == "correction"
        or s.kind == "counterexample"
        and s.parent is not None
        or not s.complete
    ):
        return propose(db, s)
    key = archive.remember(db, doc)
    if key:
        parent = s.parent
        if s.kind == "correction":
            db.execute(
                """INSERT INTO decisions(id,kind,ended,end_known) VALUES(?,'fact',?,?)
                   ON CONFLICT(id) DO UPDATE SET ended=excluded.ended,end_known=excluded.end_known""",
                (parent, s.effective, today()),
            )
            db.execute("DELETE FROM proposals WHERE parent=?", (parent,))
            parent = None
        db.execute(
            "INSERT INTO decisions(id,kind,parent,learned) VALUES(?,?,?,?)",
            (key, s.kind, parent, today()),
        )
    return key


def resolve(db, key, accept):
    row = db.execute("SELECT candidate FROM proposals WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("没有匹配的待核对原话")
    db.execute("DELETE FROM proposals WHERE id=?", (key,))
    if not accept:
        return None
    s = Statement(*json.loads(row[0]))
    return record(db, s, approved=True)


def available(row, when="", *, hindsight=False):
    """Both the fact and its validity interval have a recording time."""
    if not when:
        return not row["ended"] and not row["parent_ended"]
    if not valid_day(when) or not row["dated"] or row["dated"] > when:
        return False
    if not hindsight and row["created"] > when:
        return False
    for prefix in ("", "parent_"):
        ended = row[prefix + "ended"]
        if ended and ended <= when and (hindsight or row[prefix + "end_known"] <= when):
            return False
    return True
