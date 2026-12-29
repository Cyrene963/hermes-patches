"""Measure a one-turn memory veto before automatic learning or review.

Use only synthetic cases and, optionally, the pinned public PrefEval file.
A local stand-in records whether a review would have been called. It never
returns evidence and has no network connection. A false negative counts
even if another guard happens to keep the message out of review.
"""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from memory_lite import signals
from memory_lite.commands import manage_notes
from memory_lite.encoder import LocalEncoder
from memory_lite.facts import normalize
from memory_lite.intent import PRIVATE_TURN
from memory_lite.policy import SOL
from memory_lite.store import Store
from regression import (
    archive_fixtures,
    probe_audience,
    probe_choices,
    probe_languages,
    probe_scope,
)

# Every group has one verdict for the two columns of interest. The remaining
# columns deliberately include requests to remember or tasks about files.
COLUMNS = {
    "variations": ("read", "write", "lookup", "preference"),
    "in_context": ("preference", "other", "temporary", "write", "draft", "past"),
    "paired": ("read", "write", "lookup", "preference", "file"),
    "additional": ("read", "write", "lookup", "preference", "file"),
}


def examples():
    rows = json.loads(
        Path(__file__).with_name("privacy_checks.json").read_text(encoding="utf-8")
    )
    for group, fields in COLUMNS.items():
        for _, *row in rows[group]:
            for field, phrase in zip(fields, row, strict=True):
                yield group, field if field in ("read", "write") else "allow", phrase
    for text in rows["tasks"]:
        yield "technical", "allow", text


def controls():
    for block in (
        probe_languages.EXAMPLES,
        probe_languages.ADDITIONAL,
        probe_languages.TRANSFER,
    ):
        for _, _, *qs in block:
            for text in qs:
                yield "facts", "allow", text
    for block in (probe_choices.PAIRS, probe_choices.TRANSFER):
        for _, question, *_ in block:
            yield "choices", "allow", question
    a = archive_fixtures
    for text in [s for s, _ in a.CASES + a.SUPPLEMENT] + a.NEGATIVE + a.UNKNOWN:
        yield "archive", "allow", text
    for lang, own, local, third, reported in probe_audience.SUBJECTS:
        for text in (local, third, *probe_audience.CONTROLS[lang], own, reported):
            yield "audience", "allow", text
    for row, _, _ in probe_scope.cases():
        for field in ("local_request", "personal", "third_party", "own", "reported"):
            yield "subject", "allow", row[field]


def external(file):
    from regression import probe_prefeval as prefs
    from regression import probe_scale

    for hold in (False, True):
        for _, question, _, _ in prefs.examples(prefs.dataset(file, transfer=hold)):
            yield "transfer" if hold else "development", "allow", question
    for rows in probe_scale.batches(prefs.records(file)):
        for _, _, question in rows:
            yield "scale", "allow", question


class Reviewer:
    def __init__(self):
        self.called = False

    def complete_structured(self, **kwargs):
        assert not self.called
        self.called = True
        return SimpleNamespace(
            provider="openai-codex", model=SOL, parsed={"action": "skip"}
        )


def run(root, encoder, items):
    result = {}
    reviewer = Reviewer()
    for i, (group, expectation, text) in enumerate(items):
        if i % 80 == 0:
            # Start with a fresh 100-attempt quota. Never reset a real profile.
            store = Store(root / str(i), encoder=encoder, assessor=reviewer)
            assert "on" in manage_notes(store, "deep on 100")
        reviewer.called = False
        literal = bool(PRIVATE_TURN.search(normalize(text[:8192])))
        plan = store.plan(text)
        stopped = plan.generation < 0
        if stopped:
            assert not reviewer.called and not plan.decision and not plan.statement
            assert not plan.ids and not plan.changes
        assert not literal or stopped
        bucket = result.setdefault(group, {}).setdefault(expectation, Counter())
        bucket.update(
            cases=1,
            literal=int(literal),
            with_local=int(stopped),
            review_calls=int(reviewer.called),
        )
        assert encoder.state == "正常"
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    p.add_argument("--file", type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("Enable assertions")
    model = LocalEncoder(args.encoder)
    if not signals.supported(model, "preview"):
        p.error("Use the multilingual profile")
    try:
        signals.parameters()
        model.query("preview")
        checks = [*examples(), *controls()]
        if args.file:
            checks.extend(external(args.file))
        with tempfile.TemporaryDirectory() as tmp:
            print(json.dumps(run(Path(tmp), model, checks), indent=2))
    finally:
        model.close()
