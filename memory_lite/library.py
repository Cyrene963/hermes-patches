"""Retrieve candidate sources, never infer intent, authorship, or truth from rank."""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from . import archive, decisions
from .encoder import LocalEncoder, Unavailable
from .i18n import label as ui_label
from .i18n import text as tx
from .policy import DEEP_HITS

SHORTLIST_SIZE = 8

DETAIL = """SELECT d.id, d.excerpt, d.speaker, d.locator, d.dated, d.collection, c.name,
         coalesce(x.learned,c.created) AS created,coalesce(x.kind,'source') AS kind,
         x.parent, x.ended, x.end_known, p.ended AS parent_ended, p.end_known AS parent_end_known,
         v.prior AS revises,
         EXISTS(SELECT 1 FROM archive_manual m WHERE m.id=d.id) AS manual
         FROM documents d JOIN collections c ON d.collection=c.id
         LEFT JOIN decisions x ON x.id=d.id LEFT JOIN decisions p ON p.id=x.parent
         LEFT JOIN decision_revisions v ON v.revision=d.id"""


@dataclass(frozen=True)
class Hit:
    key: int
    rank: float | None = None
    cosine: float | None = None
    linked: bool = False


@dataclass(frozen=True)
class Source:
    hit: Hit
    row: object = field(repr=False)


def keywords(text):
    """Full runs plus character pairs, weighted by corpus frequency inside FTS5."""
    runs = list(archive.units(text))
    whole = [x for x in runs if 2 <= len(x) <= 24]
    pairs = [run[i : i + 2] for run in runs for i in range(len(run) - 1)]
    if len(pairs) > 16:
        pairs = [pairs[i * (len(pairs) - 1) // 15] for i in range(16)]
    terms = list(dict.fromkeys(whole[:8] + pairs))
    return " OR ".join('"' + archive.terms(x) + '"' for x in terms)


def read(db, keys, role="owner"):
    if not keys or len(keys) > 64:
        return {}
    sql = DETAIL + " WHERE d.speaker=? AND d.id IN (" + ",".join("?" * len(keys)) + ")"
    return {r["id"]: r for r in db.execute(sql, (role, *keys))}


def related(db, row, when="", *, hindsight=False):
    """Return an entire decision and its currently applicable observations.

    Stop at five records. Even the largest response budget can only fit four.
    A historical query excludes observations the owner could not know yet.
    """
    if row["parent"]:
        row = read(db, [row["parent"]]).get(row["parent"])
        if row is None or not decisions.available(row, when, hindsight=hindsight):
            return []
    group = [row]
    if row["kind"] not in {"choice", "criterion"}:
        return group
    sql = DETAIL + " WHERE d.speaker='owner' AND x.parent=?"
    params = [row["id"]]
    if when:
        sql += " AND d.dated <= ?"
        params.append(when)
        if not hindsight:
            sql += " AND coalesce(x.learned,c.created) <= ?"
            params.append(when)
    for child in db.execute(sql + " ORDER BY x.id", params):
        if decisions.available(child, when, hindsight=hindsight):
            group.append(child)
            if len(group) > DEEP_HITS:
                break
    return group


def _sparse(db, role, query, restricted=False, current=False):
    expr = keywords(query)
    if not expr:
        return []
    rows = db.execute(
        """SELECT t.rowid FROM archive_terms t
           CROSS JOIN documents d INDEXED BY document_access ON d.id=t.rowid
           WHERE archive_terms MATCH ? AND d.speaker=?"""
        + (" AND d.id NOT IN (SELECT id FROM archive_manual)" if restricted else "")
        + (" AND d.id NOT IN (SELECT id FROM archive_superseded)" if current else "")
        + " ORDER BY rank LIMIT 32",
        (expr, role),
    )
    return [row[0] for row in rows]


def _fuse(*lists):
    scores = defaultdict(float)
    for seq in lists:
        for position, key in enumerate(seq, 1):
            scores[key] += 1 / (60 + position)
    return sorted(scores, key=scores.get, reverse=True)


def _shortlist(dense, lexical, allowed):
    """Reserve dense slots even when a cross-script query has no lexical overlap."""
    order = [k for k in _fuse(dense, lexical) if k in allowed]
    selected = set([k for k in dense if k in allowed][:6])
    selected.update([k for k in lexical if k in allowed][:2])
    selected.update(order[:6] if len(selected) < 6 else ())
    return [k for k in order if k in selected][:SHORTLIST_SIZE]


def _eligible(db, pool, role, recent, automatic=True):
    """Check all IDs in the covering index. Fetch text only for the shortlist."""
    if not pool or len(pool) > 64:
        return set()
    sql = "SELECT d.id FROM documents d INDEXED BY document_access"
    if recent:
        sql += """ LEFT JOIN decisions x ON x.id=d.id
                   LEFT JOIN decisions p ON p.id=x.parent"""
    sql += " WHERE d.speaker=? AND d.id IN (" + ",".join("?" * len(pool)) + ")"
    if automatic:
        sql += " AND d.id NOT IN (SELECT id FROM archive_manual)"
    if recent:
        sql += " AND x.ended IS NULL AND p.ended IS NULL"
    return {r[0] for r in db.execute(sql, (role, *pool))}


def unchanged(db, generation):
    return generation == db.execute("SELECT generation FROM preferences").fetchone()[0]


def search(
    store,
    query,
    generation,
    *,
    role="owner",
    recent=True,
    thorough=True,
    vector=None,
    automatic=True,
):
    """One short read per stage. An edit invalidates the entire candidate set."""
    if (
        store.member is not None
        or role not in archive.ROLES
        or not isinstance(query, str)
    ):
        return []
    query = query.strip()
    if not 2 <= len(query) <= 480 or not archive.public_text(query):
        return []
    with store.connect() as db:
        db.execute("BEGIN")
        if (
            not unchanged(db, generation)
            or not db.execute(
                "SELECT 1 FROM documents WHERE speaker=? LIMIT 1", (role,)
            ).fetchone()
        ):
            return []
        stamp = db.execute("SELECT stamp FROM archive_state").fetchone()[0]
        restricted = (
            automatic
            and role == "owner"
            and bool(db.execute("SELECT 1 FROM archive_manual LIMIT 1").fetchone())
        )
        # Reject old versions before either top-32 cutoff. Otherwise a
        # frequently corrected fact can crowd its own replacement out.
        current = (
            recent
            and role == "owner"
            and bool(
                db.execute(
                    "SELECT 1 FROM decisions WHERE ended IS NOT NULL LIMIT 1"
                ).fetchone()
            )
        )
        lexical = _sparse(db, role, query, restricted, current)
        ready = db.execute("SELECT 1 FROM archive_vectors LIMIT 1").fetchone()
    dense = {}
    model = store.encoder
    if model is not None and ready and hasattr(model, "nearest"):
        try:
            # LocalEncoder accepts the already verified vector of this exact
            # stripped query. Custom backends keep their existing text API.
            prompt = (
                vector
                if vector is not None and isinstance(model, LocalEncoder)
                else query
            )
            scope = role
            if isinstance(model, LocalEncoder):
                if current:
                    scope = "automatic-current" if restricted else "current"
                elif restricted:
                    scope = "automatic"
            dense = dict(model.nearest(store.path, stamp, scope, prompt))
        except (Unavailable, sqlite3.Error, OSError, ValueError):
            model = None
    pool = _fuse(dense, lexical)
    with store.connect() as db:
        db.execute("BEGIN")
        if not unchanged(db, generation):
            return []
        allowed = _eligible(db, pool, role, recent, automatic)
        keys = _shortlist(dense, lexical, allowed)
        rows = read(db, keys, role)
    if not keys:
        return []
    scores = {}
    if model is not None:
        try:

            def rerank(batch):
                if batch:
                    scores.update(
                        zip(
                            batch,
                            model.rank(query, [rows[k]["excerpt"] for k in batch]),
                            strict=True,
                        )
                    )

            rerank(keys[:2])
            high = sorted(scores.values(), reverse=True)
            if len(high) == 2 and (thorough or high[0] <= 1 or high[0] - high[1] <= 2):
                rerank(keys[2:])
        except (Unavailable, sqlite3.Error, OSError, ValueError):
            scores = {}
    # Even weak alternatives remain available to the judge for broader questions.
    # No threshold can certify that a document answers a question.
    keys.sort(key=lambda k: scores.get(k, float("-inf")), reverse=True)
    with store.connect() as db:
        db.execute("BEGIN")
        if not unchanged(db, generation):
            return []
        hits = [Hit(k, scores.get(k), dense.get(k)) for k in keys]
        if role == "owner":
            linked = []
            for k in keys[:2]:
                if rows[k]["parent"]:
                    linked.append(rows[k]["parent"])
                linked.extend(
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM decisions WHERE parent=? ORDER BY id DESC LIMIT 2",
                        (k,),
                    )
                )
            extra = read(db, linked)
            for k, r in extra.items():
                if (
                    k not in keys
                    and (not automatic or not r["manual"])
                    and (not recent or decisions.available(r))
                ):
                    hits.insert(2, Hit(k, linked=True))
                    rows[k] = r
        return [Source(h, rows[h.key]) for h in hits[:SHORTLIST_SIZE]]


def preview(store, query, *, why=False, role="owner"):
    if store.member is not None:
        return None
    with store.connect() as db:
        generation = db.execute("SELECT generation FROM preferences").fetchone()[0]
    sources = search(store, query, generation, role=role, automatic=False)
    return describe(sources, role, why)


def explain(store, generation, sources, selected):
    """Show what would leave the device first, including linked records.

    Scoring runs outside the original read transaction. If a preference or
    document changed in the meantime even an empty selection is stale.
    """
    with store.connect() as db:
        db.execute("BEGIN")
        if not unchanged(db, generation):
            return None
        indexed = {s.hit.key: s for s in sources}
        missing = [k for k in selected if k not in indexed]
        for key, row in read(db, missing).items():
            indexed[key] = Source(Hit(key, linked=True), row)
        if not all(k in indexed for k in selected):
            return None
        first = [indexed.pop(k) for k in selected]
        return describe([*first, *indexed.values()], "owner", True)


def describe(sources, role, why):
    if not sources:
        return None
    lines = [
        tx(
            "Local candidates. Check that each supports the answer.",
            "本机相关候选，未判断是否足以回答",
        )
    ]
    for s in sources[:4]:
        r, h = s.row, s.hit
        detail = ""
        if why:
            detail = (
                tx(" · Linked", " · 关联") if h.linked else tx(" · Text", " · 全文")
            )
            if h.cosine is not None:
                detail = f" · E5 {h.cosine:.3f}"
            if h.rank is not None:
                detail += f" · BGE {h.rank:.2f}"
        if r["manual"]:
            detail += tx(" · Manual only", " · 仅手动")
        lines.append(
            f"d{h.key} {ui_label(role)} · {ui_label(r['kind'])} · {r['dated'] or tx('undated', '日期未知')}{detail} · {r['excerpt']}"
        )
    return "\n".join(lines)


def grep(db, phrase, role="owner"):
    if not 3 <= len(phrase) <= 80 or not archive.displayable(phrase):
        raise ValueError("原文检索需要 3 至 80 个字符")
    if not db.execute("SELECT 1 FROM documents LIMIT 1").fetchone():
        return None
    literal = '"' + phrase.replace('"', '""') + '"'
    rows = db.execute(
        """SELECT d.id, d.locator, c.name, d.original FROM archive_text t
           JOIN documents d ON t.rowid=d.id JOIN collections c ON d.collection=c.id
           WHERE archive_text MATCH ? AND d.speaker=? LIMIT 5""",
        (literal, role),
    )
    result = []
    for key, loc, name, original in rows:
        pos = original.find(phrase)
        if pos < 0:
            # An earlier character can expand under casefold (for example ß).
            # Convert the matching offset back to the original text.
            pos = original.casefold().find(phrase.casefold())
            if pos >= 0:
                width = 0
                for i, c in enumerate(original):
                    width += len(c.casefold())
                    if width > pos:
                        pos = i
                        break
        offset = max(0, min(pos - 22, len(original) - 120))
        result.append(f"d{key} · {name}/{loc} · " + original[offset : offset + 120])
    return "\n".join(result)
