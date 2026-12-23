"""LongMemEval-S source retrieval on the fixed public English benchmark.

This measures delivery of evidence via the Hermes request middleware. No
generation, grading model, network, live profile, or raw text in the output.
Only the user side is eligible. Assistant-history questions are out of scope.
"""

import argparse
import hashlib
import json
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from memory_lite import archive, decisions
from memory_lite.commands import manage_notes
from memory_lite.reflection import DIRECT
from memory_lite.store import Store
from migration.import_archive import _spans
from regression.probe_behavior import deliver
from regression.probe_scale import Trace

# https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned
REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"


def samples(path):
    """One conversation at a time, using top-level offsets in this exact pinned file."""
    with open(path, "rb") as f:
        assert f.readline() == b"[\n"
        part = []
        for line in f:
            if line.strip() == b"]" and not part:
                break
            part.append(line)
            if line.rstrip() in (b"    },", b"    }"):
                yield json.loads(b"".join(part).rstrip().removesuffix(b","))
                part = []
        assert not part


def partition(path):
    """Stratified split, independent of question order or retrieval outcomes."""
    groups = defaultdict(list)
    for i, row in enumerate(samples(path)):
        category = row["question_type"]
        if category == "single-session-assistant":
            continue
        code = row["question_id"]
        if code.endswith("_abs"):
            category = "abstain"
        groups[category].append((hashlib.sha256(code.encode()).digest(), i))
    return {
        i: (category, "dev" if j % 2 else "test")
        for category, group in groups.items()
        for j, (_, i) in enumerate(sorted(group))
    }


def inputs(row):
    """Drop IDs, answers, labels and every assistant turn before ingestion."""
    for i, (date, session) in enumerate(
        zip(row["haystack_dates"], row["haystack_sessions"], strict=True)
    ):
        day = date.split()[0].replace("/", "-")
        for j, turn in enumerate(session):
            if turn["role"] == "user":
                yield (i, j), day, turn["content"]


def pieces(turn, day, raw):
    if not archive.public_text(raw):
        raise ValueError("Skipped input")
    lines = raw.replace("\t", " ").strip().split("\n")
    if any(not archive.displayable(line) for line in lines):
        raise ValueError("Skipped input")
    spans = (s for line in lines for s in _spans(line.strip()))
    return [
        archive.Document(f"t{turn}.{p}", "owner", day, text, text).validate()
        for p, text in enumerate(spans)
    ]


def populate(store, messages):
    """One throwaway archive per question. Align doc IDs to source turn positions."""
    origins, quotes, counts = {}, {}, Counter()
    with store.connect(write=True) as db:
        archive.prepare(db)
        source = archive.collection(db, "Dialogue", "trial")
        for index, (coord, day, raw) in enumerate(messages):
            counts["turns"] += 1
            try:
                docs = pieces(index, day, raw)
            except ValueError:
                counts["rejected"] += 1
                continue
            if len(docs) > 1:
                counts["split"] += 1
            for doc in docs:
                key = archive.append(db, source, doc)
                if key is None:
                    counts["duplicates"] += 1
                    continue
                origins[key] = coord
                quotes[key] = doc.excerpt
        archive.invalidate(db)
    assert archive.index(store) == len(origins)
    counts["indexed"] = len(origins)
    return origins, quotes, counts


def marked(row):
    """Labels are used only in evaluation or to remove evidence for a control."""
    gold = {
        (i, j)
        for i, session in enumerate(row["haystack_sessions"])
        for j, turn in enumerate(session)
        if turn["role"] == "user" and turn.get("has_answer") is True
    }
    assert gold
    return gold


def capacity(row, origin, quotes, scored):
    """How many distinct marked turns could fit under a specified byte cap?

    This uses the score annotations *after* delivery. For each marked user
    turn it keeps the shortest scored fragment. An ideal selector could
    rank them shortest first. It cannot turn a fragment into a full answer.
    All rows originated as unannotated, dated owner source records.
    """
    gold = marked(row)
    available = {}
    for key, coord in origin.items():
        if coord not in gold or quotes[key] not in scored:
            continue
        day = row["haystack_dates"][coord[0]].split()[0].replace("/", "-")
        line = f"\nd{key} {day} source · {quotes[key]}"
        size = len(line.encode())
        if coord not in available or size < available[coord]:
            available[coord] = size
    bounds = {}
    for cap, limit in ((640, 3), (1536, 4)):
        used = len(DIRECT.encode())
        found = 0
        for n in sorted(available.values())[:limit]:
            used += n
            if used > cap:
                break
            found += 1
        bounds[f"fit_{cap}_marks"] = found
        bounds[f"fit_{cap}_all"] = int(found == len(gold))
    return bounds


def withdrawal(store, row, origin, quotes, *, max_bytes=640):
    """Redo the same request after explicitly removing every marked source."""
    gold = marked(row)
    remove = {key for key, coord in origin.items() if coord in gold}
    with store.connect(write=True) as db:
        for key in sorted(remove):
            archive.withdraw(db, "d", key)
    store.encoder.clear()
    kept = {k: v for k, v in quotes.items() if k not in remove}
    chosen, size, _ = deliver(store, row["question"], kept, max_bytes=max_bytes)
    assert store.encoder.state == "正常"
    assert remove.isdisjoint(chosen) and remove.isdisjoint(store.encoder.dense)
    assert set(store.encoder.scored) <= set(kept.values())
    return {
        "withdrawals": 1,
        "withdrawn_sources": len(remove),
        "after_withdrawal_any": int(bool(chosen)),
        "after_withdrawal_bytes": size,
    }


def measure(row, encoder, *, withdraw=False, timeline=False):
    encoder.clear()
    with tempfile.TemporaryDirectory() as folder:
        store = Store(folder, encoder=encoder, language="en")
        origin, quotes, counts = populate(store, inputs(row))
        max_bytes = 1536 if timeline else 640
        if timeline:
            manage_notes(store, "deep timeline")
            with store.connect() as db:
                assert decisions.controls(db).archive_mode == "timeline"
        chosen, size, _ = deliver(store, row["question"], quotes, max_bytes=max_bytes)
        assert encoder.state == "正常"
        # Score only after the request. No annotation is exposed to a model.
        dense = {origin[k] for k in encoder.dense}
        scored = set(encoder.scored)
        reranked = {origin[k] for k, s in quotes.items() if s in scored}
        attached = {origin[k] for k in chosen}
        assert attached <= reranked
        counts.update(
            questions=1,
            bytes=size,
            documents=len(chosen),
            has_evidence=int(bool(chosen)),
            no_search=int(not encoder.dense),
            requests_reranked=int(bool(encoder.scored)),
            pairs_reranked=len(encoder.scored),
        )
        if not row["question_id"].endswith("_abs"):
            counts.update(score(row, set(origin.values()), dense, reranked, attached))
            counts.update(capacity(row, origin, quotes, scored))
            if withdraw:
                counts.update(
                    withdrawal(store, row, origin, quotes, max_bytes=max_bytes)
                )
    return counts


def score(row, stored, dense, reranked, attached):
    """Count a marked turn once even when two fragments reach the model."""
    gold = marked(row)
    result = Counter(marked=len(gold), extra=int(bool(attached - gold)))
    for name, keys in (
        ("indexed", stored),
        ("dense", dense),
        ("reranked", reranked),
        ("attached", attached),
    ):
        result[name + "_marks"] = len(keys & gold)
        result[name + "_any"] = int(bool(keys & gold))
        result[name + "_all"] = int(gold <= keys)
    if row["question_type"] == "knowledge-update":

        def chronology(pos):
            stamp = row["haystack_dates"][pos[0]].split()
            return stamp[0], stamp[-1], pos

        latest = max(gold, key=chronology)
        result["latest"] = int(latest in attached)
        result["earlier_only"] = int(bool(gold & attached) and latest not in attached)
    return result


def verified(path):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA256:
            raise ValueError("Expected the pinned longmemeval_s_cleaned.json")
    plan = partition(path)
    assert len(plan) == 444
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--encoder", required=True, type=Path)
    parser.add_argument("--split", choices=["dev", "test", "both"], default="both")
    parser.add_argument(
        "--withdraw",
        action="store_true",
        help="Repeat answerable requests after removing all annotated user turns.",
    )
    parser.add_argument("--timeline", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    plan = verified(args.data)
    encoder = Trace(args.encoder)
    results = defaultdict(Counter)
    try:
        for i, row in enumerate(samples(args.data)):
            if i in plan:
                category, split = plan[i]
                if args.split in (split, "both"):
                    results[split + "/" + category].update(
                        measure(
                            row, encoder, withdraw=args.withdraw, timeline=args.timeline
                        )
                    )
    finally:
        encoder.close()
    print(json.dumps(results, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
