"""Validate exposure and answer accounting with fictional archives and scores."""

from collections import Counter

import pytest

from regression import probe_changes as updates
from regression import probe_qualifiers as probe
from tests.test_decisions import Enc


class Ranking(Enc):
    state = "正常"
    multilingual = True

    def __init__(self, row):
        self.explicit = {row[k] for k in ("original", "revised", "exception")}

    def nearest(self, *_):
        return [(7, 0.99), (1, 0.98), (2, 0.97)]

    def rank(self, query, lines):
        return [1.0 if line in self.explicit else -7.0 for line in lines]


def test_change_design_is_counterbalanced():
    rows = updates.cases()
    assert (
        len(rows)
        == len({r["topic"] for r in rows})
        == len({r["language"] for r in rows})
        == 20
    )
    for r in rows:
        assert len(set(r.values())) == 10
        assert not any(
            r[k] in q
            for k in ("original", "exception", "revised")
            for q in (r["usual"], r["changed"])
        )


@pytest.mark.parametrize("index", [0, 1])
def test_exceptions_preserve_original_but_replacements_retire_it(tmp_path, index):
    row = updates.cases()[index]
    result = updates.observe(tmp_path, Ranking(row), index, row)
    assert len(result) == 10
    first, second = ("A", "B") if index == 0 else ("B", "A")
    assert result["original"]["target"] == first
    assert result["one_day"]["target"] == second
    assert result["again"] == result["pending"] == result["original"]
    assert result["exception"]["target"] == second
    assert result["usual_linked"]["target"] == first
    assert result["new_setting"]["target"] == result["withdrawn"]["target"] == "X"
    assert result["unlinked"]["original"] and result["unlinked"]["later"]
    assert not result["approved"]["original"] and result["approved"]["later"]
    assert not result["withdrawn"]["size"]
    calls = Counter()

    def model(text):
        calls[text] += 1
        assert text.endswith("X. Insufficient evidence")
        return "X"

    counts = updates.summarize([result], model)
    assert sum(calls.values()) == 30
    assert counts["pending"]["plugin"] == 0
    assert counts["new_setting"]["plugin"] == 1
    assert counts["withdrawn"]["empty"] == counts["withdrawn"]["given"] == 1
    assert counts["exception"]["both"] == counts["usual_linked"]["both"] == 1
    assert not any(c["other"] for c in counts.values())


def test_probe_routes_and_counts():
    rows = probe.rows()
    assert len(rows) == len({row["lang"] for row in rows}) == 30
    assert all(row["target"] != row["lang"] for row in rows)
    assert sum(map(len, probe.SOURCES.values())) == 14
    row = rows[0]
    trial = {}
    for book, cases in probe.SOURCES.items():
        notes = probe.notes(0, row, book)
        assert len(notes) == len(set(notes)) == 7 + (book == "both")
        for case, target in cases.items():
            trial[book + "." + case] = {
                "a": target == "a",
                "b": target == "b",
                "extra": 0,
                "bytes": 0,
                "no_search": False,
            }
    result = probe.totals([trial] * 30)
    assert result["ordinary"]["correct"] == 30
    assert result["present"]["correct"] == 180
    assert result["absent"]["questions"] == 180 and not result["absent"]["wrong"]
    assert result["ambiguous"]["neither"] == 30
    after = {k: dict(v) for k, v in trial.items()}
    after["both.cross"]["b"] = False
    after["only_b.first"]["b"] = True
    after["ordinary.non_person"]["a"] = False
    after["both.ambiguous"]["a"] = True
    delta = probe.compare([trial], [after])
    assert delta["added"] == 2
    assert delta["lost"] == delta["lost_cross"] == delta["lost_ordinary"] == 1
    assert delta["new_singleton"] == 1
    reverse = probe.compare([after], [trial])
    assert reverse["removed_simple"] == reverse["removed_when_absent"] == 1


def test_unseen_one_person_cases_are_all_paired():
    sources = probe.SINGLE
    rows = probe.rows(sources)
    assert len(rows) == len({r["lang"] for r in rows}) == 24
    assert probe.revision() != probe.revision(sources)
    data = {r["a"] for r in probe.rows()} | {r["b"] for r in probe.rows()}
    for i, row in enumerate(rows):
        assert row["lang"] != row["target"] and row["a"] not in data
        assert len({row[k] for k in sources["only_a"]}) == 5
        assert len(set(probe.notes(i, row, "only_a"))) == 7
    simulated = {
        "only_a." + case: {
            "a": True,
            "b": False,
            "extra": 0,
            "bytes": 1,
            "no_search": False,
        }
        for case in sources["only_a"]
    }
    fixed = {
        key: dict(result, a=key.endswith(("first", "alias")))
        for key, result in simulated.items()
    }
    totals = probe.totals([simulated] * 24, sources)
    assert totals["present"]["correct"] == 72
    assert totals["absent"]["wrong"] == 48
    changes = probe.compare([simulated], [fixed], sources)
    assert changes["lost"] == changes["lost_cross"] == 1
    assert changes["removed_when_absent"] == 2
