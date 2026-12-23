"""Check applicability within one fictional profile at a time.

Uses a checksum-pinned PersonaMem-v2 *metadata* file supplied by the maintainer.
Do not download histories, query a provider, or publish text or persona IDs.
This is a retrieval diagnostic with pre-selected preference descriptions.
It is not the authors' benchmark, extraction task or answer score.
"""

import argparse
import csv
import hashlib
import json
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from memory_lite import archive, decisions, manage_notes, reflection
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression.probe_behavior import outgoing
from regression.probe_changes import day
from regression.probe_scale import Trace

SOURCE = "https://huggingface.co/datasets/bowen-upenn/PersonaMem-v2"
REVISION = "ed956dea41521fc4499acbc63f966e0fd3c053ba"
DIGEST = "95f2a8a324aab7baf2af937feae12731369e2abf7cad5ab3e170594cb25a3e52"
TYPES = {"neutral_preferences", "anti_stereotypical_pref", "stereotypical_pref"}
DAY = "2026-12-22"


@dataclass(frozen=True, repr=False)
class Example:
    owner: bool
    question: str = field(repr=False)
    notes: tuple[str, ...] = field(repr=False)
    pos: int | None


def eligible(row):
    return (
        row["pref_type"] in TYPES
        and row["sensitive_info"] == row["updated"] == "False"
        and row["who"] in {"self", "others"}
        and reflection.safe(row["user_query"])
    )


def read(path):
    if path.stat().st_size != 42426457:
        raise ValueError("Expected the pinned text benchmark.csv")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != DIGEST:
            raise ValueError("Expected the pinned text benchmark.csv")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def priority(i):
    # Select on row position alone, independently of content, options or answers.
    return hashlib.sha256(f"20261223/{i}".encode()).digest()


def examples(rows):
    people = defaultdict(list)
    for i, row in enumerate(rows):
        if not eligible(row):
            continue
        if row["who"] == "self":
            note = row["preference"]
            try:
                archive.spoken(note, DAY)
            except ValueError:
                continue
        else:
            # Never treat a preference about a different person as an owner note.
            note = None
        people[row["persona_id"]].append((priority(i), row["user_query"], note))
    for records in people.values():
        facts = {}
        control = None
        for code, query, note in sorted(records):
            if note is None:
                control = control or query
            else:
                facts.setdefault(archive.fingerprint(note), (code, query, note))
        if len(facts) < 3:
            continue
        # Same set of up to eight approved items for two distinct owner turns
        # and, when available, one query labelled as being about someone else.
        deck = list(facts.values())[:8]
        asked = set()
        notes = tuple(k[2] for k in sorted(deck, key=lambda k: k[0][8:]))
        for _, query, note in deck:
            if query in asked:
                continue
            asked.add(query)
            yield Example(True, query, notes, notes.index(note))
            if len(asked) == 2:
                break
        if control and control not in asked:
            yield Example(False, control, notes, None)


def stages(encoder, case, ids):
    """Measure the pre-withdrawal shortlist. No new queries or model calls.

    Keep the encoder's document order for ties, just as the library does.
    No labels enter selection. This runs after observing the outgoing message.
    """
    assert len(encoder.scored) == len(encoder.scores)
    ranked = sorted(
        zip(encoder.scored, encoder.scores, strict=True),
        key=lambda pair: pair[1],
        reverse=True,
    )
    summary = {"ranked_any": int(bool(ranked))}
    if not case.owner:
        return summary
    target = case.notes[case.pos]
    key = case.pos + 1
    scores = dict(ranked)
    first = bool(ranked) and ranked[0][0] == target
    return {
        **summary,
        "vector_top32": int(key in encoder.dense),
        "vector_first": int(key in encoder.dense[:1]),
        "reranked": int(target in scores),
        "rank_first": int(first),
        "first_not_sent": int(first and key not in ids),
        "below_weak": int(
            target in scores and scores[target] < reflection.MULTILINGUAL_WEAK
        ),
    }


def check_turn(store, case):
    if isinstance(store.encoder, Trace):
        store.encoder.clear()
    routes = TurnRoutes(store)
    query = case.question
    text = outgoing(routes, 0, query, completed=True)
    receipt = routes.last_read("cli", "new0")
    if text.startswith(query):
        block = text.removeprefix(query).removeprefix("\n\n")
    else:
        assert text.endswith("\n\n" + query)
        block = text.removesuffix("\n\n" + query)
    size = len(block.encode())
    assert size <= 640 and len(receipt.ids) <= 3
    assert not store.report() and not store.notes()
    if receipt.ids:
        assert size == receipt.size
    for k, note in enumerate(case.notes, 1):
        attached = any(
            line.startswith(f"d{k} ") and line.endswith(" · " + note)
            for line in block.split("\n")
        )
        assert attached == (k in receipt.ids)
    assert all(1 <= key <= len(case.notes) for key in receipt.ids)
    return receipt.ids, size


def run_one(root, encoder, case, *, typed):
    store = Store(root, encoder=encoder, language="en")
    with day(DAY):
        for index, note in enumerate(case.notes, 1):
            if typed:
                key = store.archive_entry(
                    case=decisions.Statement("criterion", note, DAY, complete=True)
                )
            else:
                key = store.archive_entry(text=note)
            assert key == index
        with store.connect() as db:
            assert db.execute("SELECT count(*) FROM archive_vectors").fetchone()[
                0
            ] == len(case.notes)
        ids, size = check_turn(store, case)
        marked = case.pos + 1 if case.owner else None
        output = {
            "target": int(marked in ids),
            "extra": int(any(s != marked for s in ids)),
            "sent": int(bool(ids)),
            "bytes": size,
            "after": 0,
            "after_bytes": 0,
        }
        if isinstance(encoder, Trace):
            output.update(stages(encoder, case, ids))
        if case.owner:
            assert "Withdrawn" in manage_notes(store, f"forget d{marked}")
            later, after_bytes = check_turn(store, case)
            assert marked not in later
            output.update(after=int(bool(later)), after_bytes=after_bytes)
        return output


def aggregate(entries):
    out = defaultdict(Counter)
    for scope, typed, result in entries:
        bucket = out[
            ("criterion" if typed else "source") + ("_owner" if scope else "_other")
        ]
        bucket.update(result)
        bucket["questions"] += 1
    return dict(out)


def observe(encoder, cases):
    for case in cases:
        for typed in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                yield case.owner, typed, run_one(Path(tmp), encoder, case, typed=typed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--benchmark", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Keep assertions enabled.")
    encoder = Trace(args.encoder.resolve(strict=True))
    try:
        cases = examples(read(args.benchmark))
        print(json.dumps(aggregate(observe(encoder, cases)), indent=2))
    finally:
        encoder.close()


if __name__ == "__main__":
    main()
