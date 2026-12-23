"""Check same-name relationships, paraphrases, language changes and missing people.

One independent notebook per source combination. No answer model. Each item
records whether the intended source, a different person and any background
source reached the outgoing request. Only aggregate counts and per-case indicators enter the report.
"""

import argparse
import hashlib
import json
import random
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from memory_lite.store import Store
from regression import probe_behavior as behavior
from regression.probe_scale import BACKGROUND, Trace

# Compare the same requests without the intended person in the archive.
# 'third' names a new person. A bare name is answerable only in a one-person book.
SOURCES = {
    "both": {
        "first": "a",
        "second": "b",
        "alias": "a",
        "cross": "b",
        "contrast": "b",
        "ambiguous": None,
    },
    "only_a": {
        "second": None,
        "cross": None,
        "contrast": None,
        "third": None,
        "recall": "a",
    },
    "only_b": {"first": None, "alias": None},
    "ordinary": {"non_person": "a"},
}

SINGLE = {
    "only_a": {
        "first": "a",
        "alias": "a",
        "cross": "a",
        "second": None,
        "contrast": None,
    },
}


def rows(sources=SOURCES):
    if sources is SINGLE:
        path = Path(__file__).with_name("single_person_checks.json")
        return json.loads(path.read_text(encoding="utf-8"))
    path = Path(__file__).with_name("people_checks.json")
    people = json.loads(path.read_text(encoding="utf-8"))
    other = path.with_name("ordinary_checks.json")
    controls = json.loads(other.read_text(encoding="utf-8"))
    return [
        {**row, "control": control, "non_person": control[2]}
        for row, control in zip(people, controls, strict=True)
    ]


def revision(sources=SOURCES):
    data = json.dumps([rows(sources), BACKGROUND, sources], ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def notes(i, row, book):
    rng = random.Random(48723 + i)
    records = rng.sample(BACKGROUND, 6)
    if book == "ordinary":
        records.append(row["control"][1])
    else:
        records.extend(row[p] for p in "ab" if book in ("both", "only_" + p))
    rng.shuffle(records)
    return records


def check(root, i, row, encoder, sources=SOURCES):
    items = {}
    for book, cases in sources.items():
        store = Store(root / book, encoder=encoder)
        values = notes(i, row, book)
        behavior.record_examples(store, values)
        quotes = dict(enumerate(values, 1))
        for case in cases:
            encoder.clear()
            ids, size, _ = behavior.deliver(store, row[case], quotes)
            picked = {quotes[k] for k in ids}
            assert encoder.state == "正常" and picked <= set(encoder.scored)
            first = row["control"][1] if book == "ordinary" else row["a"]
            second = row.get("b")
            items[book + "." + case] = {
                "a": first in picked,
                "b": second in picked,
                "extra": len(picked - {first, second}),
                "bytes": size,
                "no_search": not encoder.dense,
            }
    return items


def totals(items, sources=SOURCES):
    counts = defaultdict(Counter)
    for trial in items:
        for book, cases in sources.items():
            for case, target in cases.items():
                step = trial[book + "." + case]
                n = int(step["a"]) + int(step["b"])
                c = Counter(
                    questions=1,
                    other_material=int(bool(step["extra"])),
                    no_search=int(step["no_search"]),
                    bytes=step["bytes"],
                )
                if case == "ambiguous":
                    group = "ambiguous"
                    c.update(
                        both=int(n == 2), singleton=int(n == 1), neither=int(n == 0)
                    )
                elif target is None:
                    group = "absent"
                    c.update(wrong=int(n > 0))
                else:
                    group = "ordinary" if book == "ordinary" else "present"
                    c.update(
                        correct=int(step[target]),
                        wrong=int(n > int(step[target])),
                        only_correct=int(step[target] and n == 1),
                    )
                counts[group].update(c)
                counts[group + "/" + case].update(c)
    return counts


def compare(previous, current, sources=SOURCES):
    """Pair by item. A smaller aggregate count can still hide new failures."""
    changes = Counter()
    for a, b in zip(previous, current, strict=True):
        for book, cases in sources.items():
            for case, target in cases.items():
                key = book + "." + case
                old, new = a[key], b[key]
                changes["added"] += any(new[t] and not old[t] for t in "ab")
                changes["extra_increase"] += new["extra"] > old["extra"]
                if case == "ambiguous":
                    changes["new_singleton"] += (
                        new["a"] != new["b"] and old["a"] == old["b"]
                    )
                elif target:
                    lost = old[target] and not new[target]
                    changes["lost_ordinary" if book == "ordinary" else "lost"] += lost
                    changes["lost_cross"] += lost and case == "cross"
                else:
                    removed = any(old[t] and not new[t] for t in "ab")
                    changes["removed_when_absent"] += removed
                    changes["removed_simple"] += removed and case in {"first", "second"}
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="Prior JSON on the same fixtures")
    parser.add_argument(
        "--single", action="store_true", help="Use the separate one-person test set"
    )
    args = parser.parse_args()
    sources = SINGLE if args.single else SOURCES
    encoder = Trace(args.encoder)
    if not __debug__ or not encoder.multilingual:
        parser.error("Use the multilingual runtime with assertions enabled.")
    items = []
    try:
        for i, row in enumerate(rows(sources)):
            with tempfile.TemporaryDirectory() as directory:
                items.append(check(Path(directory), i, row, encoder, sources))
    finally:
        encoder.close()
    report = {
        "fixtures": revision(sources),
        "totals": totals(items, sources),
        "items": items,
    }
    if args.compare:
        older = json.loads(args.compare.read_text(encoding="utf-8"))
        if older["fixtures"] != report["fixtures"]:
            parser.error("The two reports have different fixtures")
        report["paired"] = compare(older["items"], items, sources)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
