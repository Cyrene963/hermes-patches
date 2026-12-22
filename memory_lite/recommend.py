"""Local, provisional context for a choice that has no direct archive answer.

The two linear tests use only the pinned multilingual E5 representation.
They cannot create memories, authorize tools, promote a model or label a person.
See regression/fit_preferences.py for the complete artificial calibration set.
"""

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from . import archive, decisions, library
from .encoder import ENGINE, Unavailable, unpack

# Generated with this calibration set. Unmatched coefficients disable only this path.
PARAMETERS = "82307377e83be8ba1334d5bb9185b48101e19057002b4595c3935233dd7d4d4d"

# Scores on this embedding revision, not probabilities. Keep low-confidence
# suggestions out of retrieval even when they are the best available match.
MIN_REQUEST = 0.10
MIN_PREFERENCE = 0.25
MIN_RELEVANCE = 0.24
MIN_LEAD = 0.08


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


@dataclass(frozen=True)
class Role:
    typical: tuple
    weights: tuple
    intercept: float

    def strength(self, vector):
        return _dot(vector, self.weights) + self.intercept

    def centered(self, vector):
        residual = [x - y for x, y in zip(vector, self.typical, strict=True)]
        norm = math.sqrt(_dot(residual, residual))
        if not 1e-6 < norm < math.inf:
            raise ValueError()
        return [x / norm for x in residual]


@cache
def _roles():
    # Cache only the generic reference directions. No user vectors or messages.
    raw = (
        Path(__file__)
        .with_name("preferences.json")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    if hashlib.sha256(raw).hexdigest() != PARAMETERS:
        raise ValueError()
    data = json.loads(raw)
    if data["engine"] != ENGINE:
        raise ValueError()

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
        ((_dot(q, role.centered(v)), k) for k, v in docs.items()), reverse=True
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


def match(store, generation, text, sources):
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
        query = enc.query(text.strip())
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
