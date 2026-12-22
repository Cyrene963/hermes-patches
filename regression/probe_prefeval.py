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
from regression.probe_behavior import outgoing

REVISION = "1b20e0f944d7665f435e24eb8b76f4d45d83c419"
SHA256 = "31185e1241fa495f4585ed03bb7adc94dd4b87407246b83be2ada1c0c94787fe"
TOPICS = {
    "education_learning_styles": 31,
    "education_resources": 54,
    "entertain_music_book": 56,
    "professional_work_location_style": 36,
    "shop_technology": 35,
}


def dataset(path):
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
    groups = {k: [(p, q) for t, p, q in rows if k == t] for k in TOPICS}
    assert {k: len(v) for k, v in groups.items()} == TOPICS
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


def one(folder, encoder, query, notes, pos):
    store = Store(folder, encoder=encoder)
    for i, line in enumerate(notes, 1):
        assert store.archive_entry(text=line) == i
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == len(
            notes
        )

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
    args = p.parse_args()
    if not __debug__:
        p.error("Enable assertions")
    groups = dataset(args.file)
    enc = LocalEncoder(args.encoder)
    try:
        print(json.dumps(evaluate(enc, groups), indent=2))
    finally:
        enc.close()
