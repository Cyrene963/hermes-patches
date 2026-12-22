"""Optional synthetic archive benchmark. Never accepts an existing user's profile."""

import argparse
import json
import math
import random
import resource
import tempfile
import time
from pathlib import Path

from memory_lite import archive, library
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from migration.import_archive import apply, read
from regression.archive_fixtures import (
    CASES,
    CHARS,
    NEGATIVE,
    SUPPLEMENT,
    UNKNOWN,
    N,
    item,
    raw,
)
from regression.probe_behavior import outgoing


def generate(path):
    with path.open("x") as f:
        for i in range(1, N + 1):
            day, _, who, _, _, _, excerpt = item(i)
            f.write(
                json.dumps(
                    {
                        "locator": f"row-{i}",
                        "dated": day,
                        "speaker": "owner" if who == "本人" else "other",
                        "excerpt": excerpt,
                        "original": raw(i, excerpt),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


def distribution(xs):
    ordered = sorted(xs)
    return {
        name: round(ordered[math.ceil(len(xs) * p) - 1], 3)
        for name, p in (("p50", 0.5), ("p95", 0.95), ("maximum", 1))
    }


def report(rows, key):
    positive = [r for r in rows if r["gold"]]
    negative = [r for r in rows if not r["gold"]]
    return {
        "top1": sum(bool(r[key]) and r[key][0] == r["gold"] for r in positive),
        "any": sum(r["gold"] in r[key] for r in positive),
        "missing": sum(not r[key] for r in positive),
        "positive": len(positive),
        "unanswerable_with_candidate": sum(bool(r[key]) for r in negative),
        "negative": len(negative),
    }


def measure(db, *, count=False, prompts=None):
    if count:
        import tiktoken

        tokenizer = tiktoken.get_encoding("o200k_base")
    with db.connect() as con:
        assert tuple(
            con.execute(
                "SELECT count(*),sum(length(original)) FROM documents"
            ).fetchone()
        ) == (N, CHARS)
        assert con.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == N
        generation = con.execute("SELECT generation FROM preferences").fetchone()[0]
    tests = [(q, key, "initial") for q, key in CASES + [(q, None) for q in NEGATIVE]]
    tests.extend(
        (q, key, "additional") for q, key in SUPPLEMENT + [(q, None) for q in UNKNOWN]
    )
    random.Random(250).shuffle(tests)
    results = []
    start = time.perf_counter()
    cold = library.search(db, "我的备用电池放哪儿了？", generation)
    cold_ms = (time.perf_counter() - start) * 1000
    assert cold and cold[0].hit.key == 60111 and cold[0].hit.rank is not None, (
        "Cold retrieval failed",
        db.encoder.state,
        [(s.hit.key, s.hit.rank) for s in cold],
    )
    for q, key, group in tests:
        start = time.perf_counter()
        plan = db.plan(q)
        ctx = db.context(plan) or ""
        elapsed = (time.perf_counter() - start) * 1000
        if prompts is not None:
            # Read the real request outside the measured interval. A guarded
            # writing turn puts references before the question. Never move
            # these records to the end when measuring a generator.
            wire = outgoing(TurnRoutes(db), len(results), q)
            prompts.append((q, key, ctx, wire))
        # The independent second query is outside the timing. It measures what
        # was in the candidate pool before any turn-level gating.
        raw_hits = library.search(db, q, generation)
        assert any(r.hit.rank is not None for r in raw_hits), db.encoder.state
        assert all(s.row["speaker"] == "owner" for s in raw_hits)
        shown = [
            s.hit.key
            for s in raw_hits
            if f"d{s.hit.key} " in ctx and s.row["excerpt"] in ctx
        ]
        if plan.decision:
            shown = [k for k in plan.decision.ids if k in shown]
        assert len(ctx.encode()) <= 640 and 40000 not in shown
        results.append(
            {
                "question": q,
                "gold": key,
                "group": group,
                "candidates": [s.hit.key for s in raw_hits],
                "logits": [
                    round(s.hit.rank, 3) if s.hit.rank is not None else None
                    for s in raw_hits
                ],
                "similarities": [
                    round(s.hit.cosine, 3) if s.hit.cosine is not None else None
                    for s in raw_hits
                ],
                "shown": shown,
                "bytes": len(ctx.encode()),
                "ms": round(elapsed, 3),
            }
        )
        if count:
            results[-1]["tokens"] = len(tokenizer.encode_ordinary(ctx))
    measured = {
        "rows": N,
        "characters": CHARS,
        "multilingual": db.encoder.multilingual,
        "db_bytes": db.path.stat().st_size,
        "initial_start_ms": round(cold_ms, 3),
        "warm_ms": distribution([r["ms"] for r in results]),
        "added_bytes": distribution([r["bytes"] for r in results]),
        "counts": {
            group: {
                key: report([r for r in results if r["group"] == group], key)
                for key in ("candidates", "shown")
            }
            for group in ("initial", "additional")
        },
        "trials": results,
    }
    if count:
        measured["context_tokens_est"] = distribution([r["tokens"] for r in results])
        measured["total_context_tokens_est"] = sum(r["tokens"] for r in results)
    return measured


def check_append(store):
    """Compare a one-record refresh and a full rebuild of the same matrix."""
    model = store.encoder
    sentence = "My cobalt compass is kept in the astronomy club's yellow cabinet."

    def nearest(role="owner"):
        with store.connect() as db:
            version = db.execute("SELECT stamp FROM archive_state").fetchone()[0]
        start = time.perf_counter()
        hits = model.nearest(store.path, version, role, sentence)
        return hits, round(1000 * (time.perf_counter() - start), 3)

    nearest()
    key = store.archive_entry(text=sentence)
    assert isinstance(key, int) and key > N
    incremental, append_ms = nearest()
    assert incremental[0][0] == key
    isolated, _ = nearest("other")
    assert key not in dict(isolated)
    rebuilt, reload_ms = nearest()
    assert rebuilt == incremental
    with store.connect(write=True) as db:
        archive.withdraw(db, "d", key)
    after, _ = nearest()
    assert key not in dict(after)
    return {
        "append_query_ms": append_ms,
        "reload_query_ms": reload_ms,
        "same_neighbors_and_scores": True,
        "withdrawal": True,
    }


def growth_series(store):
    """32 real E5 saves and immediate vector queries, on the synthetic archive only."""
    import hashlib

    from memory_lite.encoder_worker import follows

    def spec(role="owner"):
        with store.connect() as db:
            version = db.execute("SELECT stamp FROM archive_state").fetchone()[0]
        return (store.path, version, role)

    def nearest(arg, text):
        return store.encoder.nearest(*arg, text)

    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == N
    previous = spec()
    assert nearest(previous, "Where did I store my tools?")
    writes, searches, totals = [], [], []
    ids = set()
    trace = hashlib.sha256()
    for i in range(32):
        sentence = f"I put the drawing for model {i + 1} in folder {i + 31} on the workshop shelf."
        started = time.perf_counter()
        key = store.archive_entry(text=sentence)
        saved = time.perf_counter()
        now = spec()
        hits = nearest(now, sentence)
        end = time.perf_counter()
        assert isinstance(key, int) and key > N and key not in ids
        assert len(hits) == 32 and key in dict(hits)
        assert follows(previous, now)
        trace.update(json.dumps(hits, separators=(",", ":")).encode())
        ids.add(key)
        previous = now
        writes.append((saved - started) * 1000)
        searches.append((end - saved) * 1000)
        totals.append((end - started) * 1000)
    assert not ids.intersection(dict(nearest(spec("other"), sentence)))
    assert nearest(spec(), sentence) == hits
    with store.connect(write=True) as db:
        for key in sorted(ids):
            archive.withdraw(db, "d", key)
    assert not ids.intersection(dict(nearest(spec(), sentence)))
    return {
        "queries": len(writes),
        "save_ms": distribution(writes),
        "nearest_ms": distribution(searches),
        "combined_ms": distribution(totals),
        "neighbor_trace": trace.hexdigest(),
        "last_query_equal_after_reload": True,
        "withdrawn": True,
    }


def build(folder, model, *, count=False, prompts=None, growth=False):
    data = folder / "source.jsonl"
    generate(data)
    store = Store(folder / "trial", encoder=model)
    start = time.perf_counter()
    receipt, _ = read(data, "lab")
    validated = time.perf_counter()
    assert apply(store, data, "lab", receipt) == (1, N, 0)
    indexed = time.perf_counter()
    assert archive.index(store) == N
    end = time.perf_counter()
    model.close()
    result = {
        "preview_s": round(validated - start, 3),
        "ingest_s": round(indexed - validated, 3),
        "vector_s": round(end - indexed, 3),
        **measure(store, count=count, prompts=prompts),
        "append": check_append(store),
    }
    if growth:
        result["growth"] = growth_series(store)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    p.add_argument("--server", type=Path)
    p.add_argument("--model", type=Path)
    p.add_argument(
        "--count", action="store_true", help="Estimate context tokens with tiktoken"
    )
    p.add_argument(
        "--growth",
        action="store_true",
        help="Time 32 extra saves and immediate E5 searches",
    )
    a = p.parse_args()
    if bool(a.server) != bool(a.model):
        p.error("Use --server and --model together for the offline answer check")
    prompts = [] if a.server else None
    if not __debug__:
        p.error("Enable assertions")
    model = LocalEncoder(a.encoder.resolve())
    try:
        with tempfile.TemporaryDirectory() as work:
            output = build(
                Path(work), model, count=a.count, prompts=prompts, growth=a.growth
            )
    finally:
        model.close()
    output["worker_peak_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    if prompts:
        from regression.probe_behavior import generator
        from regression.probe_grounding import verify_quotes

        with generator(
            a.server.resolve(strict=True), a.model.resolve(strict=True)
        ) as sock:
            output["quote_check"] = verify_quotes(prompts, sock)
    print(json.dumps(output, ensure_ascii=False, indent=2))
