"""Contract tests are scripted. Evaluate the real retriever separately."""

from pathlib import Path

import pytest

from regression import probe_case_transfer as probe
from tests.test_foresight import Ranking


def test_matched_controls_and_different_owners_are_not_mixed(tmp_path):
    cases = probe.scenarios()
    assert len(cases) == 24 and len({r["language"] for r in cases}) == 13
    assert len({r["id"] for r in cases}) == 24
    for i, row in enumerate(cases):
        rival = cases[(i + 12) % 24]
        assert row["first"] != row["second"]
        assert len(set(row.values())) == len(row)
        exact = probe.observe(tmp_path / str(i), Ranking(row["choice"]), row, rival, i)
        assert set(exact) == {
            "forecast",
            "other",
            "detail",
            "usual",
            "temporary",
            "changed",
            "linked",
            "withdrawn",
        }
        forecast = exact["forecast"]["plugin"]
        for field in ("choice", "outcome", "counterexample"):
            assert row[field] in forecast
            assert rival[field] not in forecast
            assert row[field] not in exact["withdrawn"]["plugin"]
        assert exact["forecast"]["target"] and not exact["forecast"]["rival"]
        assert exact["withdrawn"]["plugin"] == row["forecast"]
        assert row["counterexample"] not in exact["changed"]["plugin"]
        assert row["counterexample"] in exact["linked"]["plugin"]
        assert row["changed"] == exact["linked"]["none"] == exact["changed"]["none"]
        assert all(e["bytes"] <= 640 for e in exact.values())


@pytest.mark.parametrize("order", [0, 1])
def test_other_profile_counts_as_a_rival_even_if_selected_alone(tmp_path, order):
    own, other = probe.scenarios()[order : order + 2]
    result = probe.observe(tmp_path, Ranking(other["choice"]), own, other, order)
    for key in ("forecast", "other", "withdrawn", "detail"):
        assert not result[key]["target"] and result[key]["rival"]
        assert own["choice"] not in result[key]["plugin"]
        assert other["choice"] in result[key]["plugin"]


def test_scores_cannot_award_a_supported_guess_without_a_source(monkeypatch, tmp_path):
    row, other = probe.scenarios()[:2]
    monkeypatch.setattr(probe, "scenarios", lambda: [row])
    item = probe.observe(Path(tmp_path), Ranking(), row, other, 0)
    turns = []

    def choose(rule, prompt):
        assert "A. " + row["first"] in prompt
        assert "B. " + row["second"] in prompt
        turns.append((rule, prompt))
        return "A"

    scores = probe.summarize([item], choose)
    assert len(turns) == 10
    assert scores["forecast"]["plugin"] == scores["usual"]["plugin"] == 1
    assert scores["forecast"]["supported"] == scores["usual"]["supported"] == 0
    assert not scores["temporary"]["plugin"] and not scores["linked"]["plugin"]
    assert all("plugin" not in scores[k] for k in ("withdrawn", "detail", "other"))
    assert all(row["outcome"] not in question for _, question in turns)
    with pytest.raises(ValueError):
        probe.summarize([])
