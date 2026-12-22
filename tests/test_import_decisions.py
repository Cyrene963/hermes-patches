"""Reviewed decisions can retain their role and links without using a model."""

from collections import Counter

import pytest

from memory_lite import archive, decisions, library, manage_notes
from memory_lite.store import Store
from migration import import_archive as loader
from regression.probe_journal import example, probe
from tests.test_archive import Encoder, data, dump

CHOICE = "Elegí la sala espaciosa a pesar del ruido."
RESULT = "En la primera reunión no se oía bien la grabación."
EXCEPTION = "小组讨论时，隔音比面积重要。"
ADVICE = "友人には広い部屋を勧めました。"


def item(text, kind, key, **overrides):
    return {**data(text), "locator": key, "kind": kind, **overrides}


def book():
    rows = example()
    assert [r["excerpt"] for r in rows] == [CHOICE, RESULT, EXCEPTION, ADVICE]
    return rows


def test_journal_uses_real_middleware_and_a_fixed_pair_of_imports(tmp_path):
    encoder = Encoder()
    untyped = probe(tmp_path, encoder, typed=False)
    annotated = probe(tmp_path, encoder, typed=True)
    assert untyped.keys() == annotated.keys()
    assert annotated["choice"]["documents"] == [1, 2, 3]


def test_foreign_language_choice_keeps_results_and_counterexamples(tmp_path):
    path = dump(tmp_path / "examples.jsonl", *book())
    report = Counter()
    receipt, counts = loader.read(path, "journal", annotations=report)
    assert counts == {"owner": 4, "other": 0, "unknown": 0}
    assert report == {
        "choice": 1,
        "counterexample": 1,
        "outcome": 1,
        "advice": 1,
        "links": 2,
    }
    db = Store(tmp_path / "test", encoder=Encoder(), language="en")
    assert not db.path.exists()
    assert loader.apply(db, path, "journal", receipt) == (1, 4, 0)
    assert archive.index(db) == 4
    with db.connect() as conn:
        records = library.read(conn, (1, 2, 3, 4))
        assert all(r["created"] == decisions.today() for r in records.values())
        assert [r["id"] for r in library.related(conn, records[2])] == [1, 2, 3]
        assert not decisions.available(records[1], "2025-06-01")
        assert [
            r["id"]
            for r in library.related(conn, records[1], "2025-06-01", hindsight=True)
        ] == [1]
    db.encoder.nearest = lambda *args: [(2, 0.97)]
    db.encoder.rank = lambda _, items: [4 if x == RESULT else -7 for x in items]
    task = "How was the recording at the meeting?"
    plan = db.plan(task)
    text = db.context(plan)
    assert all(x in text for x in (CHOICE, RESULT, EXCEPTION))
    assert len(text.encode()) <= 640 and ADVICE not in text
    page = manage_notes(db, "source d1")
    assert "2025-06-01" in page and f"Recorded {decisions.today()}" in page
    assert "Outcome d2" in page and "Counterexample d3" in page and RESULT not in page
    assert "d3 · 2025-06-04 · Counterexample → d1" in manage_notes(db, "cases")
    assert not db.report()
    assert "Withdrawn" in manage_notes(db, "forget d1")
    assert not db.context(plan)
    with db.connect() as conn:
        assert set(library.read(conn, (1, 2, 3, 4))) == {4}
        assert conn.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == 1
    db.encoder.nearest = lambda *args: [(4, 0.98)]
    db.encoder.rank = lambda _, items: [5] * len(items)
    assert not db.context(db.plan("Which room would I choose?"))
    assert ADVICE in manage_notes(db, "search Which room?")


@pytest.mark.parametrize(
    "overrides",
    [
        {"speaker": "other"},
        {"speaker": "unknown"},
        {"kind": "correction"},
        {"kind": "predict"},
        {"kind": False},
        {"kind": "outcome"},
        {"kind": "source"},
        {"link": None},
        {"link": "x"},
        {"dated": ""},
        {"kind": {"action": "skip"}},
    ],
)
def test_unsupported_role_cannot_enter_library(tmp_path, overrides):
    p = dump(tmp_path / "invalid.jsonl", {**book()[0], **overrides})
    with pytest.raises(ValueError, match="第 1 行") as exc:
        loader.read(p, "journal")
    assert CHOICE not in str(exc.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"link": "d1"},
        {"link": "audio"},
        {"link": "小组"},
        {"link": True},
        {"link": "SALA"},
        {"link": ""},
        {"dated": "2024-12-20"},
        {"kind": "fact"},
        {"link": False},
    ],
)
def test_link_must_resolve_to_a_compatible_earlier_entry(tmp_path, overrides):
    rows = book()
    rows[1].update(overrides)
    p = dump(tmp_path / "invalid.jsonl", *rows)
    with pytest.raises(ValueError, match="第 2 行"):
        loader.read(p, "journal")


def test_criterion_can_have_a_counterexample_but_no_outcome(tmp_path):
    rows = book()
    rows[0]["kind"] = "criterion"
    f = dump(tmp_path / "criterion.jsonl", *rows)
    with pytest.raises(ValueError, match="第 2 行"):
        loader.read(f, "journal")
    dump(f, rows[0], rows[2], item(ADVICE, "episode", "Tokyo"))
    db = Store(tmp_path / "test")
    token, _ = loader.read(f, "journal")
    assert loader.apply(db, f, "journal", token) == (1, 3, 0)
    assert "→ d1" in manage_notes(db, "cases")


def test_annotated_duplicate_never_attaches_to_existing_data(tmp_path):
    db = Store(tmp_path / "test", language="en")
    assert db.archive_entry(text=RESULT) == 1
    path = dump(tmp_path / "mixed.jsonl", *book())
    receipt, _ = loader.read(path, "mixed")
    with pytest.raises(ValueError, match="第 2 行") as exc:
        loader.apply(db, path, "mixed", receipt)
    assert RESULT not in str(exc.value)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] == 1
        assert not conn.execute("SELECT 1 FROM decisions").fetchone()
    manage_notes(db, "forget d1")
    with pytest.raises(ValueError, match="第 2 行"):
        loader.apply(db, path, "mixed", receipt)


def test_role_edit_after_preview_invalidates_entire_batch(tmp_path):
    db = Store(tmp_path / "test")
    path = dump(tmp_path / "decision.jsonl", *book())
    receipt, _ = loader.read(path, "mixed")
    changed = book()
    changed[3]["kind"] = "criterion"
    dump(path, *changed)
    with pytest.raises(ValueError, match="回滚"):
        loader.apply(db, path, "mixed", receipt)
    with db.connect() as conn:
        for table in ("collections", "decisions", "documents", "archive_excerpts"):
            assert not conn.execute(f"SELECT 1 FROM {table}").fetchone()
    dump(path, *book())
    assert loader.apply(db, path, "mixed", receipt) == (1, 4, 0)
