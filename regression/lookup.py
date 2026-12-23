"""Bounded local lookup benchmark, synthetic aliases, no model or account."""

import json
import statistics
import tempfile
import time

from memory_lite.store import MAX_ROWS, Store, _write


def measure():
    report = {"notes": MAX_ROWS, "terms_per_note": 8, "median_ms": {}}
    with tempfile.TemporaryDirectory() as tmp:
        db = Store(tmp)
        with db.connect(write=True) as conn:
            for i in range(MAX_ROWS):
                terms = [f"term{i}_{j}" for j in range(8)]
                _write(conn, f"p{i}", terms, f"memo{i}", 1, None)
        for query in ("hello", "x" * 8192, "x" * 8170 + " term511_7"):
            times = []
            for _ in range(7):
                start = time.perf_counter()
                plan = db.plan(query)
                times.append((time.perf_counter() - start) * 1000)
            if "term" in query:
                assert "memo511" in db.context(plan)
            else:
                assert db.context(plan) is None
            report["median_ms"][len(query)] = round(statistics.median(times), 2)
    return report


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
