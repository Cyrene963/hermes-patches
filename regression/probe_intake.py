"""Test review nominations after completed turns, without saving or sending.

Every topic has two owner utterances and seven close contrasts. The optional
public questions are a false-activation check. No example text is printed.
"""

import argparse
import hashlib
import json
import tempfile
from collections import Counter
from pathlib import Path

from memory_lite.commands import manage_notes
from memory_lite.encoder import VECTOR, LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression import probe_prefeval, probe_privacy
from regression.probe_behavior import outgoing

FIELDS = (
    "stated",
    "tradeoff",
    "once",
    "imagined",
    "other",
    "draft",
    "decline",
    "second",
    "task",
)


def checks(*, transfer=False):
    file = "intake_transfer.json" if transfer else "intake_checks.json"
    data = json.loads(Path(__file__).with_name(file).read_text(encoding="utf-8"))
    for lang, *row in data:
        for field, text in zip(FIELDS, row, strict=True):
            yield lang, field, text


def controls():
    for _, group, text in probe_privacy.examples():
        if group in ("read", "write"):
            yield "", "known_decline", text
    data = json.loads(
        Path(__file__).with_name("privacy_trial.json").read_text(encoding="utf-8")
    )
    for rows in data.values():
        for r in rows:
            for text in r[1:3]:
                yield "", "known_decline", text


class Meter:
    multilingual = True

    def __init__(self, model):
        self.model = model
        self.count = 0
        self.calls = 0
        self.vectors = hashlib.sha256()

    def __getattr__(self, key):
        return getattr(self.model, key)

    def track(self, vectors):
        self.count += len(vectors)
        self.calls += 1
        for v in vectors:
            self.vectors.update(VECTOR.pack(*v))

    def screen_queries(self, items):
        result = self.model.screen_queries(items)
        self.track(result[0])
        return result

    def queries(self, items):
        result = self.model.queries(items)
        self.track(result)
        return result


def evaluate(encoder, data):
    with tempfile.TemporaryDirectory() as path:
        trial = TurnRoutes(Store(Path(path) / "trial", encoder=Meter(encoder)))
        control = TurnRoutes(Store(Path(path) / "control", encoder=Meter(encoder)))
        assert "suggest" in manage_notes(trial.store, "deep suggest")
        manage_notes(control.store, "auto off")
        total, offered = Counter(), Counter()
        by_language = {}
        for i, (lang, field, text) in enumerate(data):
            total[field] += 1
            current = outgoing(trial, i, text, completed=True)
            baseline = outgoing(control, i, text, completed=True)
            assert current == baseline == text
            review = trial.review("cli", f"new{i}")
            item = review.inbox.current(trial.store, review.scope)
            offered[field] += int(item is not None)
            if item:
                assert item.statement.quote == text.strip()
                assert text.strip() in manage_notes(
                    trial.store, "pending", review=review
                )
                if lang:
                    by_language.setdefault(lang, []).append(field)
        for key in ("count", "calls"):
            assert getattr(trial.store.encoder, key) == getattr(
                control.store.encoder, key
            )
        assert (
            trial.store.encoder.vectors.digest()
            == control.store.encoder.vectors.digest()
        )
        with trial.store.connect() as db:
            for table in (
                "documents",
                "proposals",
                "pending",
                "notes",
                "archive_vectors",
                "assessments",
                "reviews",
            ):
                assert not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        return {
            "turns": sum(total.values()),
            "queries_per_arm": trial.store.encoder.count,
            "batches_per_arm": trial.store.encoder.calls,
            "offers": {key: [offered[key], n] for key, n in total.items()},
            "by_language": by_language,
        }


def examples(path):
    yield from checks()
    yield from controls()
    if path:
        for _, preference, question in probe_prefeval.records(path):
            yield "", "public_question", question
            yield "", "public_preference", preference


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--prefeval", type=Path)
    parser.add_argument(
        "--transfer", action="store_true", help="Only the second, unseen topics"
    )
    args = parser.parse_args()
    model = LocalEncoder(args.encoder)
    try:
        if args.transfer and args.prefeval:
            parser.error("Use --transfer separately from --prefeval")
        run = checks(transfer=True) if args.transfer else examples(args.prefeval)
        print(json.dumps(evaluate(model, run), indent=2))
    finally:
        model.close()
