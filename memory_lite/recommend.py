"""Screen direct archive results, provisional preferences and past decisions.

The local linear tests use only the pinned multilingual E5 representation.
They cannot create memories, authorize tools, promote a model or label a person.
See regression/fit_preferences.py for the complete artificial calibration set.
"""

import math
import sqlite3
from dataclasses import dataclass

from . import archive, decisions, library, signals
from .encoder import ENGINE, Unavailable, unpack
from .policy import MAX_HITS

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
MIN_FORECAST = 0.15


def _unit(values):
    norm = math.sqrt(signals.dot(values, values))
    if not 1e-6 < norm < math.inf:
        raise ValueError()
    return [x / norm for x in values]


@dataclass(frozen=True)
class Role:
    typical: tuple
    weights: tuple
    intercept: float

    def strength(self, vector):
        return signals.dot(vector, self.weights) + self.intercept

    def centered(self, vector):
        residual = [x - y for x, y in zip(vector, self.typical, strict=True)]
        return _unit(residual)


def _roles():
    data = signals.parameters()

    def role(d):
        return Role(tuple(d["typical"]), tuple(d["weights"]), d["intercept"])

    return role(data["request"]), role(data["record"])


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
    if not considered or len(considered) > library.SHORTLIST_SIZE:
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


def _subject(features, mean, axis):
    """Remove the mean and the common direction fitted on matched questions."""
    delta = [x - y for x, y in zip(features, mean, strict=True)]
    projected = signals.dot(delta, axis)
    return _unit([x - projected * y for x, y in zip(delta, axis, strict=True)])


def _families(store, generation, roots):
    """Use one snapshot for all owner links and their verified local vectors."""
    with store.connect() as db:
        db.execute("BEGIN")
        if not library.unchanged(db, generation):
            raise ValueError()
        groups = {}
        for key, row in library.read(db, tuple(roots)).items():
            if row["kind"] != "choice" or row["manual"] or not decisions.available(row):
                continue
            family = library.related(db, row)
            if not 2 <= len(family) <= MAX_HITS or any(r["manual"] for r in family):
                continue
            if not any(r["kind"] == "outcome" for r in family):
                continue
            groups[key] = tuple(r["id"] for r in family)
        ids = set().union(*groups.values())
        if not ids:
            return {}, {}
        vectors = dict(_vectors(db, ids))
        if ids != vectors.keys():
            raise ValueError()
        return groups, vectors


def precedent(store, generation, vector, sources):
    """Compare complete prior decisions only for a request to use past experience.

    No inference call. No analogies from advice, isolated statements or missing
    outcomes. Selection can only nominate a root. The regular renderer verifies
    the current family again and must fit the whole group within the read budget.
    """
    if (
        store.member is not None
        or vector is None
        or not getattr(store.encoder, "multilingual", False)
    ):
        return None
    roots = {
        s.row["parent"] or s.hit.key
        for s in sources
        if s.hit.cosine is not None
        and s.hit.rank is not None
        and math.isfinite(s.hit.rank)
        and math.isfinite(s.hit.cosine)
        and s.row["speaker"] == "owner"
        and not s.row["manual"]
        and decisions.available(s.row)
        and s.row["kind"] in {"choice", "outcome", "counterexample"}
    }
    if not roots or len(roots) > library.SHORTLIST_SIZE:
        return None
    try:
        if (
            signals.strength("forecast", vector) < MIN_FORECAST
            or signals.strength("other", vector) >= MIN_OTHER
        ):
            return None
        groups, vectors = _families(store, generation, roots)
        if not groups:
            return None
        parameters = signals.parameters()
        calibration = parameters["comparison"]
        axis = calibration["axis"]
        q = _subject(vector, calibration["typical"], axis)
        offset = parameters["record"]["typical"]
        docs = {k: _subject(v, offset, axis) for k, v in vectors.items()}
        scores = []
        for key, ids in groups.items():
            pooled = _unit(
                [sum(xs) for xs in zip(*(docs[k] for k in ids), strict=True)]
            )
            scores.append((signals.dot(q, pooled), key))
        scores.sort(reverse=True)
        top, key = scores[0]
        if top >= MIN_RELEVANCE and (
            len(scores) == 1 or top - scores[1][0] >= MIN_LEAD
        ):
            return key
    except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
        return None
    return None
