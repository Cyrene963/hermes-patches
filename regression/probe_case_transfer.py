"""Fictional diaries, conditional preferences and controls.

Use different stores for each question family. Choices are supplied to the
generator only after the outgoing requests are fixed. A correct option is
weaker evidence than a useful explanation, especially in a forecast.
"""

import argparse
import json
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from memory_lite import decisions, manage_notes
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression.probe_behavior import generator, one_letter, outgoing
from regression.probe_changes import RULE, day
from regression.probe_foresight import COMMON, RULES

CASES = Path(__file__).with_name("case_transfer.json")
DAY = "2026-12-22"


def scenarios():
    return json.loads(CASES.read_text(encoding="utf-8"))


def record(store, kind, text, parent=None):
    entry = decisions.Statement(kind, text, DAY, parent=parent, complete=True)
    key = store.archive_entry(case=entry)
    assert key
    return key


def family(store, row):
    root = record(store, "choice", row["choice"])
    result = record(store, "outcome", row["outcome"], root)
    exception = record(store, "counterexample", row["counterexample"], root)
    return (root, result, exception)


def check(store, query, expected, rival=()):
    routes = TurnRoutes(store)
    text = outgoing(routes, 0, query, completed=True)
    receipt = routes.last_read("cli", "new0")
    if text == query:
        block = ""
    elif text.startswith(query + "\n\n"):
        block = text[len(query) + 2 :]
    else:
        assert text.endswith("\n\n" + query)
        block = text[: -(len(query) + 2)]
    size = len(block.encode())
    assert size <= 640 and store.encoder.state == "正常"
    ids = tuple(receipt.ids)
    if ids:
        assert size == receipt.size
    with store.connect() as db:
        rows = dict(db.execute("SELECT id,excerpt FROM documents"))
        assert set(ids) <= rows.keys()
        for k, quote in rows.items():
            assert (quote in block) == (k in ids)
    # All available members must be given together. The target is absent in
    # the withdrawal control, and unrelated in the third party and fact checks.
    assert ids in ((), expected, rival)
    return {
        "target": bool(ids and ids == expected),
        "rival": bool(ids and ids == rival),
        "bytes": size,
        "none": query,
        "plugin": text,
    }


def observe(folder, encoder, row, other, order):
    with day(DAY):
        diary = Store(folder / "diary", encoder=encoder, language="en")
        main, rival = (row, other) if order % 2 == 0 else (other, row)
        first = family(diary, main)
        second = family(diary, rival)
        correct, wrong = (first, second) if order % 2 == 0 else (second, first)
        result = {
            k: check(diary, row[k], correct, wrong)
            for k in ("forecast", "detail", "other")
        }
        assert "Withdrawn" in manage_notes(diary, f"forget d{correct[0]}")
        result["withdrawn"] = check(diary, row["forecast"], (), wrong)
        assert all(
            row[k] not in result["withdrawn"]["plugin"]
            for k in ("choice", "outcome", "counterexample")
        )
        store = Store(folder / "habits", encoder=encoder, language="en")
        key = record(store, "criterion", row["choice"])
        for label in ("usual", "temporary", "changed"):
            result[label] = check(store, row[label], (key,))
        linked = record(store, "counterexample", row["counterexample"], key)
        result["linked"] = check(store, row["changed"], (key, linked))
        return result


def collect(encoder):
    rows = scenarios()
    for i, row in enumerate(rows):
        # Keep an independent, unrelated history both before and after
        # withdrawal. Vary which group has the smaller document numbers.
        other = rows[(i + len(rows) // 2) % len(rows)]
        with tempfile.TemporaryDirectory() as tmp:
            yield observe(Path(tmp), encoder, row, other, i)


def summarize(items, predict=None):
    totals = defaultdict(Counter)
    for i, (row, answers) in enumerate(zip(scenarios(), items, strict=True)):
        regular, opposite = ("A", "B") if i % 4 in (0, 3) else ("B", "A")
        options = {regular: row["first"], opposite: row["second"]}
        conclusions = {
            "forecast": regular,
            "usual": regular,
            "temporary": opposite,
            "changed": "X",
            "linked": opposite,
        }
        suffix = (
            "\n\nA. "
            + options["A"]
            + "\nB. "
            + options["B"]
            + "\nX. Insufficient evidence"
        )
        for k, case in answers.items():
            t = totals[k]
            t.update(
                questions=1,
                target=int(case["target"]),
                rival=int(case["rival"]),
                bytes=case["bytes"],
            )
            if predict is None or k not in conclusions:
                continue
            rule = RULES["choice"] + COMMON if k == "forecast" else RULE
            for arm in ("none", "plugin"):
                vote = predict(rule, case[arm] + suffix)
                assert vote in ("A", "B", "X")
                right = vote == conclusions[k]
                t[arm] += int(right)
                if arm == "plugin":
                    t["supported"] += int(k != "changed" and right and case["target"])
                    t["abstain"] += int(vote == "X")
    return dict(totals)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", required=True, type=Path)
    p.add_argument("--model", type=Path)
    p.add_argument("--llama-server", type=Path)
    a = p.parse_args()
    if not __debug__ or bool(a.model) != bool(a.llama_server):
        p.error("Keep assertions enabled. Supply both generation arguments or neither.")
    encoder = LocalEncoder(a.encoder.resolve(strict=True))
    try:
        turns = list(collect(encoder))
    finally:
        encoder.close()
    if a.model:
        with generator(a.llama_server, a.model) as sock:
            scores = summarize(
                turns, lambda rule, text: one_letter(sock, rule, text, "ABX")[0]
            )
    else:
        scores = summarize(turns)
    print(json.dumps(scores, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
