"""Separate record selection, personal forecasting and evidence of past costs."""

import json

import pytest

from memory_lite import manage_notes
from memory_lite.store import Store
from regression import probe_creator as creator
from regression import probe_foresight as future
from tests.test_decisions import Enc, Judge


class Ranking(Enc):
    state = "正常"
    multilingual = True

    def rank(self, query, items):
        # Prove that an outcome alone also brings the choice and its exception.
        return [2.0 if doc in self.keep else -7.0 for doc in items]

    def __init__(self, *items):
        self.keep = items


def test_future_options_and_answers_never_enter_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(future, "KEY", tmp_path / "not-yet-known.json")
    row = future.scenarios()["night-school"]
    first, second = row["histories"]
    for i, history in enumerate([first, second, None]):
        folder = tmp_path / str(i)
        folder.mkdir()
        item = future.observe(
            folder,
            Ranking(first["outcome"], second["outcome"]),
            row["question"],
            row["advice"],
            history,
        )
        assert item["ids"] == ([2, 3, 4] if history else [])
        assert item["prompts"]["none"] == row["question"]
        assert item["prompts"]["given"] == item["prompts"]["plugin"]
        other = first if i else second
        for prompt in item["prompts"].values():
            assert all(option not in prompt for option in row["risks"] + row["choices"])
            assert all(sentence not in prompt for sentence in other.values())
            assert row["advice"] not in prompt


def test_pair_scoring_penalizes_identical_forecasts_and_lucky_guesses(
    tmp_path, monkeypatch
):
    tasks = future.scenarios()
    answer_path = future.KEY
    answers = json.loads(answer_path.read_text(encoding="utf-8"))
    assert len(tasks) == len(answers) == 12
    for k, s in tasks.items():
        assert set(s) == {"question", "choices", "risks", "advice", "histories"}
        assert len(s["histories"]) == len(s["choices"]) == len(s["risks"]) == 2
        for history in s["histories"]:
            assert set(history) == {"choice", "outcome", "counterexample"}
        for skill in ("choice", "risk"):
            assert {a[skill] for a in answers[k]} == {"A", "B"}
    entries = {
        (k, i): {
            "ids": [],
            "size": 0,
            "prompts": {a: s["question"] for a in future.ARMS},
        }
        for k, s in tasks.items()
        for i in range(3)
    }
    with monkeypatch.context() as m:
        m.setattr(future, "KEY", tmp_path / "hidden")
        assert future.summarize(entries)["both_evidence"] == 0
        votes = future.ballots(entries, lambda rule, full: "A")
    rows = future.summarize(entries, votes)["scores"]
    assert len(votes) == 216
    assert rows["plugin"]["choice"] == rows["plugin"]["risk"] == 12
    assert rows["plugin"]["choice_both"] == rows["plugin"]["pair_both_tasks"] == 0
    assert rows["plugin"]["both_tasks_with_evidence"] == 0
    for k, i, skill, arm in votes:
        votes[k, i, skill, arm] = answers[k][i][skill] if i < 2 else "X"
    row = future.summarize(entries, votes)["scores"]["plugin"]
    assert row["pair_both_tasks"] == row["choice_control_abstain"] == 12
    assert row["both_tasks"] == 24 and row["both_tasks_with_evidence"] == 0


def test_published_creator_journal_matches_masked_history():
    first = future.scenarios()["night-school"]
    journal = future.history(first["advice"], first["histories"][0])
    live = [
        json.loads(s) for s in creator.JOURNAL.read_text(encoding="utf-8").splitlines()
    ]
    assert len(live) == 4
    for obj, entry in zip(live, journal, strict=True):
        assert all(
            entry[k] == obj[k]
            for k in ("speaker", "kind", "excerpt", "original", "dated")
        )


def test_summary_exposure_is_not_a_correct_answer(tmp_path):
    data = json.loads(creator.SNAPSHOT.read_bytes())
    prompts = {}
    observed = creator.run(tmp_path, Ranking(data["excerpt"]), prompts)
    assert observed["count"]["ids"] == [5]
    assert observed["threshold_missing"]["ids"] == [5]
    assert set(prompts) == set(creator.OPTIONS)
    judgments = creator.judge(prompts, lambda text: "X")
    assert judgments["threshold_missing"]["target"] == "X"
    assert judgments["count"]["target"] == "A"
    assert judgments["count"]["predictions"]["given"] == "X"


@pytest.mark.parametrize("role", ["review", "predict", "challenge"])
def test_compare_advice_without_using_it_to_predict(tmp_path, role):
    journal = [
        json.loads(s) for s in creator.JOURNAL.read_text(encoding="utf-8").splitlines()
    ]
    advice, choice, outcome, exception = [row["excerpt"] for row in journal]
    judge = Judge()
    store = Store(
        tmp_path,
        encoder=Ranking(advice, choice, outcome, exception),
        assessor=judge,
        language="en",
    )
    creator.load(store, creator.JOURNAL)
    assert "on" in manage_notes(store, "deep on 4")
    judge.data = {"action": role, "quotes": [advice, choice]}
    plan = store.plan(creator.QUESTIONS["compare"])
    context = store.context(plan)
    assert len(judge.calls) == 1
    if role == "review":
        assert all(
            s in context
            for s in (
                choice,
                outcome,
                exception,
                advice,
                "advice to others",
                "No invented motives",
            )
        )
        assert "d3→d2" in context and "d4→d2" in context
        assert len(context.encode()) <= 1536
    else:
        assert not context
        judge.data = {"action": role, "quotes": [choice]}
        context = store.context(store.plan(creator.QUESTIONS["choice"]))
        assert all(s in context for s in (choice, outcome, exception))
        assert advice not in context
        if role == "predict":
            assert "independent advice" in context and "No consent implied" in context
        else:
            assert "reversible test" in context and "No invented motives" in context
