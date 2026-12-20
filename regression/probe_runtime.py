"""Real embeddings across rebuilds, tombstones and the full per-person capacity."""

import argparse
import json
import tempfile
import time
from pathlib import Path

from memory_lite.encoder import VECTOR, LocalEncoder
from memory_lite.store import MAX_ROWS, Store, _write


def snapshot(store):
    with store.connect() as db:
        return {r[0]: r[1] for r in db.execute("SELECT revision,vector FROM vectors")}


def verify(home, encoder, limit):
    db = Store(home, encoder=encoder)
    start = time.monotonic()
    for text in (
        "请记住，我的自行车停在地下车库的蓝色门旁。",
        "我写消息喜欢先说结论。",
        "星舟项目的数据库是 SQLite。",
    ):
        assert db.learn(text)
    write = time.monotonic()
    before = snapshot(db)
    assert len(before) == 3
    q = "Where did I park my bike?"
    plan = db.plan(q)
    assert "蓝色门" in db.context(plan)
    cold = time.monotonic()
    with db.connect(write=True) as con:
        # Different-length neighbors around the same records.
        for i in range(3, limit):
            _write(
                con,
                f"record{i}",
                [f"key-{i}"],
                f"第{i}号实验的温度记录在第{(i * 5) % 97}册手册。" + "附录" * (i % 8),
                1,
                None,
            )
    started = time.monotonic()
    assert db.reindex(rebuild=True) == limit
    rebuilt = time.monotonic()
    after = snapshot(db)
    assert all(after[key] == blob for key, blob in before.items())
    assert len(after) == limit and all(
        len(blob) == VECTOR.size for blob in after.values()
    )
    assert "蓝色门" in db.recall(q)
    query_time = time.monotonic() - rebuilt
    personal = next(r for r in db.notes() if r["field"] == "个人记录")
    with db.connect(write=True) as con:
        con.execute(
            "UPDATE vectors SET vector=X'01' WHERE revision=?", (personal["id"],)
        )
    assert "蓝色门" in db.recall(q)
    assert after == snapshot(db)
    plan = db.plan(q)
    db.forget(personal["name"], personal["id"])
    assert not db.context(plan)
    assert "蓝色门" not in (db.recall(q) or "")
    assert personal["id"] not in snapshot(db)
    assert not db.recall("银杏项目的数据库是什么？")
    rss = Path(f"/proc/{encoder._child.pid}/status").read_text()

    def mib(key):
        return (
            int(
                next(line for line in rss.splitlines() if line.startswith(key)).split()[
                    1
                ]
            )
            // 1024
        )

    return {
        "rows": limit,
        "document_bytes": VECTOR.size,
        "vectors_equal": True,
        "corrupt_rebuilt": True,
        "forgotten": True,
        "scope_isolated": True,
        "first_three_writes_ms": round((write - start) * 1000),
        "first_search_ms": round((cold - write) * 1000),
        "rebuild_ms": round((rebuilt - started) * 1000),
        "warm_search_ms": round(query_time * 1000),
        "worker_resident_mib": mib("VmRSS:"),
        "worker_peak_mib": mib("VmHWM:"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=MAX_ROWS)
    args = parser.parse_args()
    if not 3 <= args.rows <= MAX_ROWS or not __debug__:
        parser.error(f"Expected 3..{MAX_ROWS} records, with Python assertions enabled")
    model = LocalEncoder(args.encoder)
    try:
        with tempfile.TemporaryDirectory() as place:
            print(json.dumps(verify(place, model, args.rows)))
    finally:
        model.close()
