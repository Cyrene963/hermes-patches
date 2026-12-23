"""The model can select an owner's words. It cannot invent a record or replace one."""

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from .facts import normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions(
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, parent INTEGER, learned TEXT, ended TEXT, end_known TEXT
);
CREATE INDEX IF NOT EXISTS decision_parent ON decisions(parent);
CREATE INDEX IF NOT EXISTS decision_ended ON decisions(id) WHERE ended IS NOT NULL;
-- A correction supersedes its predecessor, not the rest of the revision chain.
-- A result or counterexample follows its actual decision, never a replacement.
CREATE VIEW IF NOT EXISTS archive_superseded AS
 SELECT id FROM decisions WHERE ended IS NOT NULL
 UNION ALL
 SELECT child.id FROM decisions prior
 CROSS JOIN decisions child ON child.parent=prior.id
 WHERE prior.ended IS NOT NULL AND child.ended IS NULL;
CREATE TABLE IF NOT EXISTS decision_revisions(
 revision INTEGER PRIMARY KEY, prior INTEGER NOT NULL UNIQUE
);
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
CREATE TRIGGER IF NOT EXISTS manual_observation AFTER INSERT ON decisions
 WHEN new.parent IN (SELECT id FROM archive_manual)
 BEGIN INSERT OR IGNORE INTO archive_manual VALUES(new.id); END;
CREATE TRIGGER IF NOT EXISTS manual_revision AFTER INSERT ON decision_revisions
 WHEN new.prior IN (SELECT id FROM archive_manual)
 BEGIN INSERT OR IGNORE INTO archive_manual VALUES(new.revision); END;
CREATE TRIGGER IF NOT EXISTS expire_revision_link AFTER DELETE ON documents BEGIN
  DELETE FROM decision_revisions WHERE revision=old.id OR prior=old.id;
END;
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


@dataclass(frozen=True)
class Controls:
    """One snapshot for routing, spending and the owner's status display."""

    day: str
    mode: str
    cap: int
    used: int
    learning: bool
    paused: bool
    generation: int
    epoch: int

    @property
    def local_writer(self):
        # Reaching the quota must never select a less restrictive writer.
        return self.learning and not self.paused and self.mode in ("read", "off")

    @property
    def suggesting(self):
        return self.learning and not self.paused and self.mode == "suggest"

    @property
    def review_allowed(self):
        return not self.paused and self.mode in ("on", "auto") and self.used < self.cap

    @property
    def archive_mode(self):
        if self.paused or self.mode == "off":
            return "off"
        return self.mode if self.review_allowed else "read"


def controls(db):
    day = today()
    row = db.execute(
        """SELECT d.mode,d.daily,coalesce(a.calls,0),p.learning,
                  EXISTS(SELECT 1 FROM automatic_pause),p.generation,p.epoch
           FROM depth d CROSS JOIN preferences p LEFT JOIN assessments a ON a.day=?
           WHERE d.id=1 AND p.singleton=1""",
        (day,),
    ).fetchone()
    return Controls(day, *row)


def reserve(store, generation):
    """Serialize the check and debit. Do not hold a lock across inference."""
    with store.connect(write=True) as db:
        state = controls(db)
        if not state.review_allowed or state.generation != generation:
            return False
        db.execute(
            """INSERT INTO assessments VALUES(?,1)
               ON CONFLICT(day) DO UPDATE SET calls=calls+1""",
            (state.day,),
        )
        return True


def _waiting(db):
    rows = db.execute("SELECT id,candidate FROM proposals").fetchall()
    for key, raw in rows:
        try:
            entry = Statement(*json.loads(raw))
        except (TypeError, ValueError, RecursionError):
            continue  # Malformed pending data must not block withdrawal.
        if isinstance(entry.quote, str):
            yield key, entry.quote


def discard_recorded(db):
    """Run once per write transaction, including a large batch import."""
    from . import archive

    for key, quote in _waiting(db):
        if archive.seen(db, quote):
            db.execute("DELETE FROM proposals WHERE id=?", (key,))


def propose(db, s):
    if db.execute("SELECT count(*) FROM proposals").fetchone()[0] >= 32 or any(
        normalize(quote) == normalize(s.quote) for _, quote in _waiting(db)
    ):
        return None
    row = db.execute(
        "INSERT OR IGNORE INTO proposals(candidate,parent) VALUES(?,?)",
        (s.dump(), s.parent),
    )
    return f"p{row.lastrowid}" if row.rowcount else None


def record(db, s, *, approved=False):
    from . import archive, library

    if s.kind not in KINDS or not valid_day(s.effective):
        raise ValueError("资料种类或日期无效")
    doc = archive.spoken(s.quote, s.effective)
    if (s.kind in {"outcome", "correction"} and s.parent is None) or (
        s.parent is not None and s.kind not in {*PARENTS, "correction"}
    ):
        return None
    if s.parent is not None:
        row = library.read(db, [s.parent]).get(s.parent)
        if not row or not available(row) or row["dated"] > s.effective:
            return None
        if s.kind in PARENTS and row["kind"] not in PARENTS[s.kind]:
            return None
    if archive.seen(db, doc.original):
        return None
    # The last reserved call may still commit after it has consumed its slot.
    if not approved and (
        controls(db).mode != "auto"
        or s.kind == "correction"
        or s.kind == "counterexample"
        and s.parent is not None
        or not s.complete
    ):
        return propose(db, s)
    key = archive.remember(db, doc)
    if key:
        kind, parent = s.kind, s.parent
        if kind == "correction":
            # A revision changes the words, not the speaker's role. Keep
            # lineage separate from the link between a choice and its result.
            db.execute(
                """INSERT INTO decisions(id,kind,ended,end_known) VALUES(?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET ended=excluded.ended,end_known=excluded.end_known""",
                (parent, row["kind"], s.effective, today()),
            )
            db.execute(
                """DELETE FROM proposals WHERE parent=? OR
                   parent IN (SELECT id FROM decisions WHERE parent=?)""",
                (parent, parent),
            )
            db.execute(
                "INSERT INTO decision_revisions(revision,prior) VALUES(?,?)",
                (key, parent),
            )
            kind, parent = row["kind"], row["parent"]
        annotate(db, key, kind, parent)
    return key


def annotate(db, key, kind, parent):
    """Record when the notebook learned a validated role, separately from the event date."""
    db.execute(
        "INSERT INTO decisions(id,kind,parent,learned) VALUES(?,?,?,?)",
        (key, kind, parent, today()),
    )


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
