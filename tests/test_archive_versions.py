"""Version visibility must be enforced before truncating the shortlist."""

from memory_lite import archive, decisions, library
from memory_lite.store import Store
from regression.probe_runtime import corrected_notebook


def test_expired_records_cannot_use_up_the_lexical_page(tmp_path):
    store = Store(tmp_path)
    q, current, manual = corrected_notebook(store)
    with store.connect() as db:
        raw = library._sparse(db, "owner", q, True)
        assert len(raw) == 32 and current not in raw and manual not in raw
        gen = decisions.controls(db).generation
        assert library._sparse(db, "owner", q, True, True) == [current]

    def hits(**kwargs):
        return [s.hit.key for s in library.search(store, q, gen, **kwargs)]

    assert hits() == [current]
    assert set(hits(automatic=False)) == {current, manual}
    assert set(hits(recent=False)) <= set(raw)
    assert hits(recent=False)
    with store.connect(write=True) as db:
        archive.withdraw(db, "d", current)
        previous = gen
        gen = decisions.controls(db).generation
    assert library.search(store, q, previous) == []
    assert hits() == []
    assert hits(automatic=False) == [manual]
    assert hits(recent=False)


def test_ended_choice_hides_its_observations_but_not_its_replacement(tmp_path):
    store = Store(tmp_path)
    with store.connect(write=True) as db:
        archive.prepare(db)

        def write(kind, text, parent=None):
            entry = decisions.Statement(kind, text, "2026-11-02", parent)
            key = decisions.record(db, entry, approved=True)
            assert key
            return key

        old = write("choice", "For the lantern I chose a removable battery.")
        evidence = write("outcome", "The lantern lasted two hours outside.", old)
        revised = write(
            "correction", "The lantern lasted three hours outside.", evidence
        )
        contrary = write("counterexample", "The lantern was too heavy to carry.", old)
        parent = write("correction", "I chose a foldable lantern with a handle.", old)
        current = write("outcome", "I carried the lantern all afternoon.", parent)
        archive.invalidate(db)
        gen = decisions.controls(db).generation
        invalid = [r[0] for r in db.execute("SELECT id FROM archive_superseded")]
        assert len(invalid) == 4
        assert set(invalid) == {old, evidence, revised, contrary}
        for k, r in library.read(db, range(1, current + 1)).items():
            assert decisions.available(r) == (k not in invalid)
        assert set(library._sparse(db, "owner", "lantern", current=True)) == {
            parent,
            current,
        }
    assert {s.hit.key for s in library.search(store, "lantern", gen)} == {
        parent,
        current,
    }


def test_old_database_adds_the_visibility_view_without_rewriting_evidence(tmp_path):
    old = Store(tmp_path)
    q, current, manual = corrected_notebook(old)
    with old.connect(write=True) as db:
        db.execute("DROP VIEW archive_superseded")
        db.execute("DROP INDEX decision_ended")

        def records(db):
            return [tuple(r) for r in db.execute("SELECT * FROM decisions ORDER BY id")]

        before = records(db)
    upgraded = Store(tmp_path)
    with upgraded.connect() as db:
        assert before == records(db)
        assert library._sparse(db, "owner", q, True, True) == [current]
        assert set(library._sparse(db, "owner", q, current=True)) == {current, manual}
