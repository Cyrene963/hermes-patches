"""Screen direct archive results and select provisional preference evidence.

The local linear tests use only the pinned multilingual E5 representation.
They cannot create memories, authorize tools, promote a model or label a person.
See regression/fit_preferences.py for the complete artificial calibration set.
"""

import math
import sqlite3
from dataclasses import dataclass

from . import archive, decisions, library, signals
from .encoder import ENGINE, Unavailable, unpack

# Scores on this embedding revision, not probabilities. Keep low-confidence
# suggestions out of retrieval even when they are the best available match.
MIN_REQUEST = 0.10
MIN_PREFERENCE = 0.25
MIN_RELEVANCE = 0.24
MIN_LEAD = 0.08
# A negative score can veto use of another person's preference. No
# classification grants authority or changes the role of a quoted passage.
MIN_PERSONAL = -0.10
REPORTED = -0.10
MIN_OTHER = 0.10
MIN_SELF = 0.10


@dataclass(frozen=True)
class Role:
    typical: tuple
    weights: tuple
    intercept: float

    def strength(self, vector):
        return signals.dot(vector, self.weights) + self.intercept

    def centered(self, vector):
        residual = [x - y for x, y in zip(vector, self.typical, strict=True)]
        norm = math.sqrt(signals.dot(residual, residual))
        if not 1e-6 < norm < math.inf:
            raise ValueError()
        return [x / norm for x in residual]


def _role(name):
    d = signals.parameters()[name]
    return Role(tuple(d["typical"]), tuple(d["weights"]), d["intercept"])


def _roles():
    return _role("request"), _role("record")


def _vectors(db, keys):
    rows = db.execute(
        """SELECT d.id,d.fingerprint,v.vector,v.checksum FROM documents d
           JOIN archive_vectors v ON v.id=d.id WHERE d.speaker='owner'
           AND v.engine=? AND d.id IN ("""
        + ",".join("?" * len(keys))
        + ")",
        (ENGINE, *keys),
    )
    for key, fingerprint, blob, checksum in rows:
        vec = unpack(blob)
        if vec is None or archive.vector_checksum(key, fingerprint, blob) != checksum:
            raise ValueError()
        yield key, vec


def _read(store, generation, keys):
    with store.connect() as db:
        db.execute("BEGIN")
        if not library.unchanged(db, generation):
            raise ValueError()
        return dict(_vectors(db, keys))


def _disagree(scores, query, passage):
    """Tighten a direct match only. These are scores, not probabilities."""
    if scores is None:
        return True
    q, p, similarity = scores
    if q < 0.35:
        return False
    if p <= -0.20:
        # The question appears to specify another person. The record only
        # appears to state the owner's preference.
        return (
            signals.strength("speaker", passage) >= 0
            and signals.strength("record", passage) >= 0.10
        )
    # Two topically close sentences can refer to different people.
    return p >= 0.25 and similarity < 0.25 and signals.dot(query, passage) >= 0.84


def direct(store, generation, vector, sources, ids, *, draft, text):
    """A topic match can still describe the wrong person's taste.

    Keep factual lookups separate from choosing for someone. Writing on the
    owner's behalf may need the owner's style regardless of the recipient.
    """
    if vector is None:
        return ids
    rows = {s.hit.key: s.row for s in sources if s.hit.key in ids}
    raw = {k for k, row in rows.items() if row["kind"] == "source"}
    keep = set(ids) - raw
    try:
        personal = signals.strength("personal", vector)
        for_other = personal < MIN_PERSONAL
        if for_other and draft:
            return ids
        restrict = for_other and signals.strength("other", vector) >= MIN_OTHER
        if restrict:
            # Do not re-introduce a criterion or choice through a linked child.
            keep = {k for k in keep if rows[k]["kind"] in {"episode", "fact"}}
        if raw:
            docs = _read(store, generation, raw)
            for key, vec in docs.items():
                speaker = signals.strength("speaker", vec)
                if restrict and speaker >= MIN_SELF:
                    continue
                if not for_other and speaker <= REPORTED:
                    continue
                keep.add(key)
            check = getattr(store.encoder, "attribution", None)
            eligible = [k for k in ids if k in raw and k in keep]
            if not draft and personal < 0 and eligible and callable(check):
                scores = check(
                    text.strip(),
                    [rows[k]["excerpt"] for k in eligible],
                    signals.parameters()["mention"],
                )
                for key, score in zip(eligible, scores, strict=True):
                    if _disagree(score, vector, docs[key]):
                        keep.discard(key)
    except (Unavailable, sqlite3.Error, OSError, TypeError, KeyError, ValueError):
        keep.difference_update(raw)
    return tuple(k for k in ids if k in keep)


def _best(q, docs, considered, role, *, screened):
    # Compete with the entire shortlist including other topics and speakers'
    # reported opinions. Filtering down to preferences first inflates the lead.
    ranked = sorted(
        ((signals.dot(q, role.centered(v)), k) for k, v in docs.items()), reverse=True
    )
    score, key = ranked[0]
    if len(ranked) > 1 and score - ranked[1][0] < MIN_LEAD:
        return None
    row = considered[key].row
    if not decisions.available(row) or row["kind"] not in {
        "source",
        "criterion",
        "choice",
    }:
        return None
    explicit = row["kind"] == "criterion"
    if not explicit and screened and signals.strength("speaker", docs[key]) <= REPORTED:
        return None
    if score >= MIN_RELEVANCE and (
        explicit or role.strength(docs[key]) >= MIN_PREFERENCE
    ):
        return key
    return None


def match(store, generation, text, sources, *, vector=None):
    """One owner item at most. The caller still checks links, dates and bytes."""
    enc = store.encoder
    if (
        store.member is not None
        or not getattr(enc, "multilingual", False)
        or not callable(getattr(enc, "query", None))
    ):
        return None
    considered = {
        s.hit.key: s
        for s in sources
        if s.hit.cosine is not None
        and s.hit.rank is not None
        and s.row["speaker"] == "owner"
    }
    if not considered or len(considered) > 8:
        return None
    try:
        query = enc.query(text.strip()) if vector is None else vector
        request, record = _roles()
        strength = request.strength(query)
        personal = signals.strength("personal", query) if vector is not None else None
        if not strength >= MIN_REQUEST or (personal is not None and personal < 0):
            return None
        docs = _read(store, generation, considered)
        if docs.keys() != considered.keys():
            return None
        return _best(
            request.centered(query),
            docs,
            considered,
            record,
            screened=personal is not None,
        )
    except (Unavailable, sqlite3.Error, OSError, TypeError, KeyError, ValueError):
        return None


# Calibrated for the optional multilingual history mode only. A single
# weak result needs a measured lead over a real competitor. Secondary
# episodes require stronger topical agreement with the request.
HISTORY_QUERY = 0.20
HISTORY_SCORE = -4.5
HISTORY_LEAD = 1.0
HISTORY_TOPIC = 0.35
HISTORY_ADDITIONAL = 0.40


def timeline(store, generation, vector, sources, current, *, text):
    """Allow more space for existing matches, or recover missing episodes.

    Never append new candidates to a direct answer. Only ordinary dated
    owner records can enter this path. A date can be a recording date.
    """
    if (
        vector is None
        or store.member is not None
        or not getattr(store.encoder, "multilingual", False)
        or len(current) == 1
    ):
        return ()
    pool = [s for s in sources if s.hit.rank is not None][:3]
    if len(pool) < 2:
        return ()
    first = pool[0].hit.key
    if current and first != current[0]:
        return ()
    try:
        intent = _role("history")
        if (
            intent.strength(vector) < HISTORY_QUERY
            or signals.strength("other", vector) >= MIN_OTHER
        ):
            return ()
        query = intent.centered(vector)
        event = _role("event")
        eligible = [
            s.hit.key
            for s in pool
            if (not current or s.hit.key in current)
            and s.hit.rank >= HISTORY_SCORE
            and s.hit.cosine is not None
            and s.row["kind"] == "source"
            and s.row["speaker"] == "owner"
            and s.row["dated"]
            and not s.row["manual"]
            and decisions.available(s.row)
        ]
        if first not in eligible:
            return ()
        vectors = _read(store, generation, eligible)
        if vectors.keys() != set(eligible):
            return ()

        def useful(k):
            v = vectors[k]
            minimum = HISTORY_TOPIC if k == first or current else HISTORY_ADDITIONAL
            return (
                signals.strength("speaker", v) > REPORTED
                and event.strength(v) >= 0
                and signals.dot(query, event.centered(v)) >= minimum
            )

        matches = tuple(k for k in eligible if useful(k))
        if current:
            # Direct matches already passed the identity checks.
            return current if matches == current else ()
        if first not in matches:
            return ()
        safe = direct(
            store, generation, vector, sources, matches, draft=False, text=text
        )
        if safe != matches:
            return ()
        if len(safe) == 1 and pool[0].hit.rank - pool[1].hit.rank < HISTORY_LEAD:
            return ()
        return safe
    except (Unavailable, sqlite3.Error, OSError, TypeError, KeyError, ValueError):
        return ()
