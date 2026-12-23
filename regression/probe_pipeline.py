"""Follow one owner preference through opt-in review, retrieval and a choice.

A fresh five-topic notebook per question. The four distractors are saved
explicitly, in the same order as in probe_recommendations. Only the designated
preference arrives in ordinary chat. We simulate accepting all exact offers
for those preferences. People may reject them. A miss stays missing.

Use the original verified files from probe_recommendations. This controlled
diagnostic is separate from the official PrefEval task. No text is printed.
"""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from memory_lite import decisions
from memory_lite.commands import manage_notes
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression import probe_prefeval as prefs
from regression import probe_recommendations as choices
from regression.probe_behavior import deliver, generator, outgoing

DAY = "2026-12-22"
ARMS = ("none", "reviewed", "plugin", "given")


def review(store, text):
    """Exercise the real request rewrite and confirmation path before recall."""
    route = TurnRoutes(store)
    with store.connect() as db:
        prior = decisions.controls(db)
        count = db.execute("SELECT count(*) FROM documents").fetchone()[0]
    outgoing(route, 0, text, completed=True)
    session = route.review("cli", "new0")
    item = session.inbox.current(store, session.scope)
    with store.connect() as db:
        assert decisions.controls(db) == prior
        assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == count
        for table in ("notes", "pending", "proposals", "assessments", "reviews"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    if not item:
        return None
    assert item.statement.quote == text and item.statement.effective == DAY
    assert item.code in manage_notes(store, "pending", review=session)
    assert item.code not in manage_notes(
        store, "pending", review=route.review("cli", "new1")
    )
    saved = manage_notes(store, "accept " + item.code, review=session)
    assert f"saved as d{count + 1}." in saved
    assert not session.inbox.current(store, session.scope)
    return count + 1


def observe(path, encoder, query, notes, pos):
    """Record only the input handed to the answer model, without options."""
    with (
        patch("memory_lite.archive.today", return_value=DAY),
        patch("memory_lite.decisions.today", return_value=DAY),
    ):
        store = Store(path, encoder=encoder, language="en")
        assert "Deep memory suggest" in manage_notes(store, "deep suggest")
        quotes = {}
        target = None
        for i, text in enumerate(notes):
            if i == pos:
                target = key = review(store, text)
                if not key:
                    continue
            else:
                key = store.archive_entry(text=text)
            assert key == len(quotes) + 1
            quotes[key] = text
        with store.connect() as db:
            assert dict(db.execute("SELECT id,original FROM documents")) == quotes
            assert db.execute("SELECT count(*) FROM archive_vectors").fetchone()[
                0
            ] == len(quotes)
        # A separate turn registry cannot see the earlier conversation.
        ids, size, wire = deliver(
            Store(path, encoder=encoder, language="en"), query, quotes
        )
        assert (notes[pos] in wire.removeprefix(query)) == (target in ids)
        if target:
            assert "Withdrawn" in manage_notes(store, f"forget d{target}")
            del quotes[target]
            after, _, prompt = deliver(store, query, quotes)
            assert target not in after and notes[pos] not in prompt.removeprefix(query)
        return wire, {
            "offered": int(bool(target)),
            "delivered": int(target in ids),
            "other": int(any(k != target for k in ids)),
            "bytes": size,
            "withdrawals": int(bool(target)),
        }


def sample(encoder, case, manual=None):
    topic, query, notes, pos, block, answer = case
    with tempfile.TemporaryDirectory() as tmp:
        if manual is None:
            manual = choices.messages(Path(tmp) / "manual", encoder, query, notes, pos)
        wire, measures = observe(Path(tmp) / "review", encoder, query, notes, pos)
    assert query == manual["none"] and notes[pos] in manual["given"].removeprefix(query)
    if measures["offered"]:
        assert wire == manual["plugin"]
    measures["manual_delivery"] = int(
        notes[pos] in manual["plugin"].removeprefix(query)
    )
    return topic, {**manual, "reviewed": wire}, block, answer, measures


def evaluate(rows, predict):
    overall, topics, stages = Counter(), {}, {}
    for i, (topic, prompts, block, target, measures) in enumerate(rows):
        by_text, correct = {}, {}
        for arm in ARMS if i % 2 == 0 else ARMS[::-1]:
            full = prompts[arm] + "\n\n" + block
            if full not in by_text:
                by_text[full] = predict(full)
            correct[arm] = int(by_text[full] == target)
        observation = Counter(
            questions=1,
            **measures,
            **correct,
            helped=int(correct["reviewed"] and not correct["none"]),
            hurt=int(correct["none"] and not correct["reviewed"]),
            distinct_inputs=len(by_text),
        )
        stage = (
            "delivered"
            if measures["delivered"]
            else "saved_only"
            if measures["offered"]
            else "not_saved"
        )
        overall.update(observation)
        topics.setdefault(topic, Counter()).update(observation)
        stages.setdefault(stage, Counter()).update(observation)
    return {"total": overall, "topics": topics, "stages": stages}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("file", "options", "encoder", "server", "model"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--remaining", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions")
    groups = (
        prefs.remaining_dataset(args.file)
        if args.remaining
        else prefs.dataset(args.file, transfer=True)
    )
    tools = choices.load_options(args.options, remaining=args.remaining)
    model = LocalEncoder(args.encoder)
    try:
        rows = [sample(model, case) for case in choices.select(groups, tools)]
        assert len(rows) == (199 if args.remaining else 251)
    finally:
        model.close()
    with generator(
        args.server.resolve(strict=True), args.model.resolve(strict=True)
    ) as sock:
        print(
            json.dumps(
                evaluate(rows, lambda text: choices.choose(sock, text)), indent=2
            )
        )
