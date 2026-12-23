"""Stress exactly the same questions with 20, 68 and 71,068 visible and hidden records.

An offline retrieval experiment using the pinned explicit preferences and
synthetic local archives. No existing Hermes profile or live model is accepted.
Every batch has one distinct preference per topic. The linked choice of answer
is not part of this test. No record, excerpt, vector or query is printed.
"""

import argparse
import json
import random
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from memory_lite import archive, decisions, reflection
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from migration.import_archive import apply, read
from regression import probe_archive, probe_languages, probe_prefeval
from regression.probe_behavior import outgoing

BACKGROUND = [
    row[1]
    for group in (
        probe_languages.EXAMPLES,
        probe_languages.ADDITIONAL,
        probe_languages.TRANSFER,
    )
    for row in group
]
FOLDS = 10
SEED = 7412


def batches(records, *, size=FOLDS):
    """Sample without replacement. Skip unsafe or duplicate input before any measurement."""
    rng = random.Random(SEED)
    grouped = defaultdict(list)
    for topic, note, query in records:
        grouped[topic].append((note, query))
    used = {archive.fingerprint(s) for s in BACKGROUND}
    result = [[] for _ in range(size)]
    for topic, items in sorted(grouped.items()):
        i = 0
        rng.shuffle(items)
        for note, query in items:
            fp = archive.fingerprint(note)
            if fp in used or not reflection.safe(query):
                continue
            try:
                archive.spoken(note, decisions.today())
            except ValueError:
                continue
            result[i].append((topic, note, query))
            used.add(fp)
            i += 1
            if i == size:
                break
        if i != size:
            raise ValueError("Insufficient distinct examples")
    for rows in result:
        rng.shuffle(rows)
    return result


class Trace(LocalEncoder):
    """Read the real shortlist returned by E5 and the inputs to BGE during one request."""

    def clear(self):
        self.dense = []
        self.scored = []
        self.scores = []

    def nearest(self, *args):
        hits = super().nearest(*args)
        self.dense.extend(k for k, _ in hits)
        return hits

    def rank(self, query, docs):
        result = super().rank(query, docs)
        self.scored.extend(docs)
        self.scores.extend(result)
        return result


def size_check(store, expected):
    with store.connect() as db:
        for table in ("documents", "archive_vectors"):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == expected


def add_batch(store, tag, lines):
    with store.connect(write=True) as db:
        archive.prepare(db)
        source = archive.collection(db, tag, tag)
        keys = [
            archive.append(db, source, archive.spoken(note, decisions.today()))
            for note in lines
        ]
        assert all(keys)
        archive.invalidate(db)
    assert archive.index(store) == len(lines)
    return source, keys


def count(store, rows, keys):
    """Observe the middleware's actual shortlist and outgoing message once per question."""
    totals = Counter()
    details = {}
    for j, (topic, note, query) in enumerate(rows):
        store.encoder.clear()
        text = outgoing(TurnRoutes(store), j, query)
        assert text.startswith(query)
        extra = text.removeprefix(query).removeprefix("\n\n")
        assert len(extra.encode()) <= 640
        assert store.encoder.scored and store.encoder.dense
        attached = note in extra
        if attached:
            assert keys and f"d{keys[j]} " in extra
        hit = bool(keys and keys[j] in store.encoder.dense)
        scored = note in store.encoder.scored
        assert not attached or scored
        row = Counter(
            questions=1,
            vector_top32=int(hit),
            reranked=int(scored),
            lexical_only_reranked=int(scored and not hit),
            dense_but_not_reranked=int(hit and not scored),
            reranked_but_not_attached=int(scored and not attached),
            target=int(attached),
            other_without_target=int(bool(extra) and not attached),
            empty=int(not extra),
            bytes=len(extra.encode()),
        )
        totals.update(row)
        details[topic] = row
    return {"total": totals, "topics": details}


def run(store, samples, preset, *, background=0, progress=None):
    """Every batch is withdrawn through the normal archive code before the next."""
    size_check(store, background)
    if preset != "topics":
        add_batch(store, "Multilingual", BACKGROUND)
        background += len(BACKGROUND)
    size_check(store, background)
    if preset == "paired":
        # The same background for both conditions. Measure the empty control
        # before adding the first batch, so even a stale index cannot see it.
        return {
            name: _measure(store, samples, name, background, progress)
            for name in ("absent", "large")
        }
    return _measure(store, samples, preset, background, progress)


def _measure(store, samples, preset, background, progress):
    output = []
    for i, rows in enumerate(samples):
        if preset == "absent":
            outcome = count(store, rows, [])
        else:
            source, keys = add_batch(store, f"Batch-{i}", [note for _, note, _ in rows])
            size_check(store, background + len(rows))
            outcome = count(store, rows, keys)
            with store.connect(write=True) as db:
                archive.withdraw(db, "a", source)
            size_check(store, background)
        output.append(outcome)
        if progress:
            progress(i, outcome)
    return summary(output)


def summary(output):
    total = Counter()
    groups = defaultdict(Counter)
    for outcome in output:
        total.update(outcome["total"])
        for topic, counters in outcome["topics"].items():
            section = (
                "dev_topics"
                if topic in probe_prefeval.TOPICS
                else "transfer_topics"
                if topic in probe_prefeval.TRANSFER
                else "additional_topics"
            )
            groups[section].update(counters)
    return {"total": total, "by_split": dict(groups)}


def populate(store, root):
    data = root / "synthetic.jsonl"
    probe_archive.generate(data)
    receipt, _ = read(data, "lab")
    assert apply(store, data, "lab", receipt) == (1, probe_archive.N, 0)
    assert archive.index(store) == probe_archive.N


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    p.add_argument("--file", type=Path, required=True)
    p.add_argument(
        "--preset",
        choices=["topics", "mixed", "large", "absent", "paired"],
        required=True,
        help="paired builds the 71k archive once, runs absent, then large",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("Enable assertions")
    samples = batches(probe_prefeval.records(args.file))
    assert len(BACKGROUND) == 48 and all(len(batch) == 20 for batch in samples)
    enc = Trace(args.encoder)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            profile = Store(folder / "profile", encoder=enc)
            base = 0
            if args.preset in {"large", "absent", "paired"}:
                populate(profile, folder)
                base = probe_archive.N
            result = run(profile, samples, args.preset, background=base)
    finally:
        enc.close()
    print(json.dumps(result, indent=2))
