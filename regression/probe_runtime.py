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


def growth(db):
    """Exercise spare capacity, a growth boundary, damaged rows and a cold refresh."""
    from memory_lite import archive

    enc = db.encoder
    q = "Which workshop shelf has my tool box?"

    def stamp():
        with db.connect() as conn:
            return conn.execute("SELECT stamp FROM archive_state").fetchone()[0]

    def hits(role="owner", version=None):
        return enc.nearest(db.path, version or stamp(), role, q)

    for index in range(1, 23):
        name = f"My tool box {index} is on workshop shelf {index}."
        key = db.archive_entry(text=name)
        assert key == index
        # All 22 records fit inside the 32-neighbor response.
        assert set(dict(hits())) == set(range(1, index + 1))
    reference, before = hits(), stamp()
    # Reusing the first vector of a multi-utterance screen must not alter
    # one score, even when the matrix is rebuilt between calls.
    vector, another = enc.queries([q, "On which shelf did I leave the spare jars?"])
    assert (
        vector != another and enc.nearest(db.path, before, "owner", vector) == reference
    )
    assert not hits("other")
    assert enc.nearest(db.path, before, "owner", vector) == reference
    assert hits("other") == [] and hits() == reference

    # Corrupt one checksum and one norm, keeping the second checksum valid.
    with db.connect(write=True) as conn:
        conn.execute("UPDATE archive_vectors SET checksum=X'FF' WHERE id=2")
        fp = conn.execute("SELECT fingerprint FROM documents WHERE id=4").fetchone()[0]
        blob = bytes(VECTOR.size)
        conn.execute(
            "UPDATE archive_vectors SET vector=?,checksum=? WHERE id=4",
            (blob, archive.vector_checksum(4, fp, blob)),
        )
        archive.withdraw(conn, "d", 8)
    filtered = hits()
    assert set(dict(filtered)) == set(range(1, 23)) - {2, 4, 8}
    assert hits(version=before) == []
    assert hits() == filtered
    assert db.archive_entry(text="My extra tool box is on the garden shelf.") == 23
    extended = hits()
    assert set(dict(extended)) == set(dict(filtered)) | {23}
    assert hits("unknown") == [] and hits() == extended
    return {
        "writes": 23,
        "corruption_and_withdrawal": True,
        "reloaded_scores_equal": True,
    }


def visibility(store):
    """A full page of manual hits must not hide the first eligible vector."""
    from memory_lite import archive, decisions, library

    enc = store.encoder
    query = "Which notebook contains my sketches?"
    for i in range(35):
        assert (
            store.archive_entry(text=f"I left drawing number {i} in my notebook.")
            == i + 1
        )
    with store.connect() as db:
        stamp = db.execute("SELECT stamp FROM archive_state").fetchone()[0]

    def top(scope):
        return enc.nearest(store.path, stamp, scope, query)

    full = top("owner")
    assert len(full) == 32
    keep = min(set(range(1, 36)) - set(dict(full)))
    with store.connect(write=True) as db:
        for k in range(1, 36):
            if k != keep:
                archive.manual_only(db, k, True)
        generation = decisions.controls(db).generation
    assert [k for k, _ in top("automatic")] == [keep]
    assert top("owner") == full
    assert [s.hit.key for s in library.search(store, query, generation)] == [keep]
    with store.connect(write=True) as db:
        archive.manual_only(db, keep, True)
        assert db.execute("SELECT stamp FROM archive_state").fetchone()[0] == stamp
    assert top("automatic") == []
    with store.connect(write=True) as db:
        archive.manual_only(db, full[0][0], False)
    assert top("automatic") == full[:1]
    assert top("owner") == full
    return {"manual_ahead": 32, "visibility_restored": True}


def corrected_notebook(store):
    """Build a case where near-duplicate old versions dominate both rankings."""
    from memory_lite import archive, decisions

    with store.connect(write=True) as db:
        archive.prepare(db)

        def add(kind, text, parent=None):
            s = decisions.Statement(kind, text, "2026-11-01", parent)
            key = decisions.record(db, s, approved=True)
            assert key
            return key

        parent = None
        for i in range(36):
            parent = add(
                "correction" if parent else "fact",
                f"My notebook with the blue cover is in drawer {i}.",
                parent,
            )
        current = add(
            "correction", "My notebook is now on the top shelf in the study.", parent
        )
        manual = add("fact", "A second notebook with the blue cover is in the garage.")
        archive.invalidate(db)
        archive.manual_only(db, manual, True)
    return "Where is my notebook with the blue cover?", current, manual


def versions(store):
    from memory_lite import archive, decisions, library

    q, latest, manual = corrected_notebook(store)
    assert archive.index(store) == 38
    with store.connect() as db:
        stamp = db.execute("SELECT stamp FROM archive_state").fetchone()[0]
        generation = decisions.controls(db).generation
        lexical = library._sparse(db, "owner", q, True)
        assert len(lexical) == 32 and latest not in lexical
        assert library._sparse(db, "owner", q, True, True) == [latest]

    def ids(scope):
        return [k for k, _ in store.encoder.nearest(store.path, stamp, scope, q)]

    history = ids("automatic")
    assert len(history) == 32 and latest not in history and manual not in history
    assert ids("automatic-current") == [latest]
    assert set(ids("current")) == {latest, manual}
    assert ids("automatic") == history
    sources = library.search(store, q, generation)
    assert [s.hit.key for s in sources] == [latest]
    assert sources[0].hit.cosine is not None and sources[0].hit.rank is not None
    with store.connect(write=True) as db:
        archive.manual_only(db, latest, True)
        generation = decisions.controls(db).generation
    assert ids("automatic-current") == []
    assert library.search(store, q, generation) == []
    assert set(ids("current")) == {latest, manual}
    return {"superseded_ahead": 32, "current_only": True, "manual_separate": True}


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
    archive_checks = growth(db)
    archive_checks.update(versions(Store(Path(home) / "versions", encoder=encoder)))
    archive_checks.update(visibility(Store(Path(home) / "mask", encoder=encoder)))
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
        "archive_growth": archive_checks,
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
