"""Local, provisional context for a choice that has no direct archive answer.

The two linear tests use only the pinned multilingual E5 representation.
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


def _best(q, docs, considered, role):
    # Compete with the entire shortlist including other topics and speakers'
    # reported opinions. Filtering down to preferences first inflates the lead.
    ranked = sorted(
        ((signals.dot(q, role.centered(v)), k) for k, v in docs.items()), reverse=True
    )
    score, key = ranked[0]
    if score < MIN_RELEVANCE or len(ranked) > 1 and score - ranked[1][0] < MIN_LEAD:
        return None
    row = considered[key].row
    if not decisions.available(row) or row["kind"] not in {
        "source",
        "criterion",
        "choice",
    }:
        return None
    if row["kind"] != "criterion" and role.strength(docs[key]) < MIN_PREFERENCE:
        return None
    return key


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
        if not request.strength(query) >= MIN_REQUEST:
            return None
        with store.connect() as db:
            db.execute("BEGIN")
            if not library.unchanged(db, generation):
                return None
            docs = dict(_vectors(db, considered))
        if docs.keys() != considered.keys():
            return None
        return _best(request.centered(query), docs, considered, record)
    except (Unavailable, sqlite3.Error, OSError, TypeError, KeyError, ValueError):
        return None
