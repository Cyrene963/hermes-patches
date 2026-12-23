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

PARAMETERS = "1e2bf89b2ea92103d567bf9f6e40df1f3519b34f178ad77ab26ec00df42f169e"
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
        return [text]
    if len(pieces) > 4:
        pieces = pieces[:2] + pieces[-2:]
    return list(dict.fromkeys([text, *pieces]))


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


def screen(encoder, text):
    """Run only for eligible automatic turns. Refuse uncertain worker failures."""
    try:
        phrases = requests(text.strip())
        vectors = encoder.queries(phrases)
        if len(vectors) != len(phrases):
            raise ValueError()
        for vector in vectors:
            score = strength("decline", vector)
            if not 0.999 < dot(vector, vector) < 1.001:
                raise ValueError()
            if score >= MIN_DECLINE:
                return Screen(withhold=True)
        return Screen(vector=vectors[0])
    except (OSError, Unavailable, TypeError, ValueError, KeyError):
        LOG.warning("memory_lite: local check unavailable, skipped automatic memory")
        return Screen(withhold=True)
