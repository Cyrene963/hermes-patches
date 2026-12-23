"""Measure transfer to external preference questions without generating any answers.

Input from https://huggingface.co/datasets/siyanzhao/prefeval_explicit
This is an isolated retrieval diagnostic. It does not reproduce the PrefEval
protocol, assign an answer score, or include any of the dataset's examples.
"""

import argparse
import hashlib
import json
import tempfile
from collections import Counter
from pathlib import Path

from memory_lite import archive, reflection
from memory_lite.commands import manage_notes
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression.probe_behavior import outgoing, record_examples

REVISION = "1b20e0f944d7665f435e24eb8b76f4d45d83c419"
SHA256 = "31185e1241fa495f4585ed03bb7adc94dd4b87407246b83be2ada1c0c94787fe"
TOPICS = {
    "education_learning_styles": 31,
    "education_resources": 54,
    "entertain_music_book": 56,
    "professional_work_location_style": 36,
    "shop_technology": 35,
}
# Five disjoint topics selected before measuring the new decision path.
TRANSFER = {
    "entertain_shows": 62,
    "entertain_sports": 52,
    "pet_ownership": 43,
    "shop_home": 56,
    "travel_transportation": 46,
}

# Separate check after adding speaker screening. Include two kinds of travel
# to make related but different questions compete inside each notebook.
ADDITIONAL = {
    "entertain_games": 51,
    "lifestyle_beauty": 53,
    "shop_fashion": 54,
    "travel_activities": 58,
    "travel_hotel": 54,
}


def records(path):
    if (
        path.stat().st_size != 169459
        or hashlib.sha256(path.read_bytes()).hexdigest() != SHA256
    ):
        raise ValueError("Expected the pinned PrefEval explicit parquet file.")
    import duckdb

    with duckdb.connect(
        config={
            "threads": 1,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "allow_unsigned_extensions": False,
        }
    ) as db:
        rows = db.execute(
            "SELECT topic,preference,question FROM read_parquet(?) "
            "WHERE preference_type='explicit_preference' ORDER BY topic,preference,question",
            [str(path.resolve(strict=True))],
        ).fetchall()
    return rows


def dataset(path, *, transfer=False, additional=False):
    if transfer and additional:
        raise ValueError("Select one comparison set at a time.")
    rows = records(path)
    topics = ADDITIONAL if additional else TRANSFER if transfer else TOPICS
    groups = {k: [(p, q) for t, p, q in rows if k == t] for k in topics}
    assert {k: len(v) for k, v in groups.items()} == topics
    return groups


def remaining(rows):
    """Five further topics, excluding previously exercised queries and quotes.

    The earlier size experiment sampled ten records per topic. Also exclude
    repeated strings, even if the pairing with a preference has changed.
    """
    from regression.probe_scale import batches

    seen = set(TOPICS) | set(TRANSFER) | set(ADDITIONAL)
    used = {s for topic, d, q in rows if topic in seen for s in (q, d)}
    used.update(s for batch in batches(rows) for _, d, q in batch for s in (q, d))
    groups = {}
    for topic, d, q in rows:
        if topic not in seen and d not in used and q not in used:
            groups.setdefault(topic, []).append((d, q))
    return groups


def remaining_dataset(path):
    groups = remaining(records(path))
    if {k: len(v) for k, v in groups.items()} != {
        "lifestyle_dietary": 46,
        "lifestyle_fit": 42,
        "lifestyle_health": 39,
        "shop_motors": 35,
        "travel_restaurant": 44,
    }:
        raise ValueError("Unexpected records in the remaining preference set")
    return groups


def examples(groups):
    """Assemble a different five-topic notebook for each question.

    Pair by sorted index, rotate the target's position and avoid duplicate
    preferences across adjacent topics. Withdrawing the exact target leaves
    four other topics. A remaining preference may still be relevant.
    """
    for topic, rows in groups.items():
        for i, (target, query) in enumerate(rows):
            assert reflection.safe(query)
            others = []
            for key, options in groups.items():
                if key == topic:
                    continue
                for j in range(len(options)):
                    other = options[(i + j) % len(options)][0]
                    if all(
                        archive.fingerprint(other) != archive.fingerprint(line)
                        for line in [target, *others]
                    ):
                        others.append(other)
                        break
                else:
                    raise ValueError("Cannot build a distinct set of preferences")
            pos = i % len(groups)
            others.insert(pos, target)
            yield topic, query, others, pos


def notebook(folder, encoder, notes):
    store = Store(folder, encoder=encoder)
    record_examples(store, notes)
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == len(
            notes
        )

    return store


def one(folder, encoder, query, notes, pos):
    store = notebook(folder, encoder, notes)

    def sent(turn):
        prompt = outgoing(TurnRoutes(store), turn, query)
        assert prompt.startswith(query)
        suffix = prompt.removeprefix(query).removeprefix("\n\n")
        assert len(suffix.encode()) <= 640
        return {i for i, line in enumerate(notes) if line in suffix}, len(
            suffix.encode()
        )

    positive, size = sent(1)
    manage_notes(store, f"forget d{pos + 1}")
    with store.connect() as db:
        assert (
            db.execute("SELECT count(*) FROM documents").fetchone()[0] == len(notes) - 1
        )
    rest, extra = sent(2)
    assert pos not in rest
    return Counter(
        questions=1,
        target_attached=int(pos in positive),
        target_only=int(positive == {pos}),
        another_attached=int(bool(positive - {pos})),
        before_bytes=size,
        other_topic_after_withdrawal=int(bool(rest)),
        after_bytes=extra,
    )


def evaluate(encoder, groups):
    results = {key: Counter() for key in groups}
    for key, query, notes, pos in examples(groups):
        with tempfile.TemporaryDirectory() as folder:
            results[key].update(one(Path(folder), encoder, query, notes, pos))
    totals = Counter()
    for counts in results.values():
        totals.update(counts)
    return {"revision": REVISION, "by_topic": results, "total": totals}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file", type=Path, required=True)
    p.add_argument("--encoder", type=Path, required=True)
    selection = p.add_mutually_exclusive_group()
    selection.add_argument(
        "--transfer", action="store_true", help="Use the first five transfer topics."
    )
    selection.add_argument(
        "--additional", action="store_true", help="Use the five additional topics."
    )
    selection.add_argument(
        "--remaining",
        action="store_true",
        help="Use only questions and sources outside the other sets and the scale sample.",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("Enable assertions")
    groups = (
        remaining_dataset(args.file)
        if args.remaining
        else dataset(args.file, transfer=args.transfer, additional=args.additional)
    )
    enc = LocalEncoder(args.encoder)
    try:
        print(json.dumps(evaluate(enc, groups), indent=2))
    finally:
        enc.close()
