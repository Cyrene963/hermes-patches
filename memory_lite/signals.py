"""Local language signals. A negative instruction can only narrow memory access.

The same E5 revision is used for retrieval. Only the calibration parameters
are cached. A classifier is never evidence of consent, identity or permission.
"""

import hashlib
import json
import logging
import math
import unicodedata
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from .encoder import ENGINE, Unavailable

PARAMETERS = "84edf8c9e1b2beb8b6f7f9b05aa01739d189c340135a568784cf1564ad065903"
MIN_DECLINE = 0.20
LOG = logging.getLogger(__name__)


@cache
def parameters():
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
    return data


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def strength(name, vector):
    model = parameters()[name]
    value = dot(vector, model["weights"]) + model["intercept"]
    if not math.isfinite(value):
        raise ValueError()
    return value


def requests(text):
    return _segments(text)[0]


def _segments(text):
    """Score the message and at most four utterances, including its ending.

    Punctuation only proposes boundaries. It is not a language detector or
    an instruction. Keep apostrophes inside words and the whole message intact.
    """
    pieces = []
    start = 0
    for i, char in enumerate(text):
        if unicodedata.category(char) == "Po" and char not in "'’":
            part = text[start:i].strip()
            if len(part) > 2:
                pieces.append(part)
            start = i + 1
    tail = text[start:].strip()
    if len(tail) > 2:
        pieces.append(tail)
    if len(pieces) < 2:
        return [text], True
    complete = len(pieces) <= 4
    if not complete:
        pieces = pieces[:2] + pieces[-2:]
    return list(dict.fromkeys([text, *pieces])), complete


def supported(encoder, text):
    return (
        getattr(encoder, "multilingual", False)
        and callable(getattr(encoder, "queries", None))
        and isinstance(text, str)
        and 2 <= len(text.strip()) <= 480
        and len(text.strip().encode()) <= 1100
    )


@dataclass(frozen=True)
class Screen:
    """A single call frame owns the vector. Never put it in a Plan or history."""

    withhold: bool = False
    vector: tuple | None = field(default=None, repr=False)
    nominated: bool = False
    epoch: int | None = None


def can_suggest(encoder):
    return (
        getattr(encoder, "multilingual", False)
        and callable(getattr(encoder, "queries", None))
        and callable(getattr(encoder, "screen_queries", None))
    )


def screen(encoder, text, *, suggest=False):
    """Run only for eligible automatic turns. Refuse uncertain worker failures."""
    try:
        phrases, complete = _segments(text.strip())
        features = ()
        if (
            suggest
            and complete
            and can_suggest(encoder)
            and 6 <= len(phrases[0])
            and len(phrases[0].encode()) <= 320
        ):
            vectors, features = encoder.screen_queries(phrases)
        else:
            vectors = encoder.queries(phrases)
        if len(vectors) != len(phrases):
            raise ValueError()
        highest = -math.inf
        for vector in vectors:
            score = strength("decline", vector)
            highest = max(highest, score)
            if not 0.999 < dot(vector, vector) < 1.001:
                raise ValueError()
            if score >= MIN_DECLINE:
                return Screen(withhold=True)
        # Require more separation from a possible refusal to nominate a
        # personal quote than to allow the existing read path. No chat call.
        nominated = (
            bool(features)
            and highest <= -0.25
            and (
                strength("suggest", features) >= 0.45
                and strength("speaker", vectors[0]) >= 0.05
            )
        )
        return Screen(vector=vectors[0], nominated=nominated)
    except (OSError, Unavailable, TypeError, ValueError, KeyError):
        LOG.warning("memory_lite: local check unavailable, skipped automatic memory")
        return Screen(withhold=True)
