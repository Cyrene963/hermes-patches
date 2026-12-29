"""The choice key may grade a response but may not take part in retrieval."""

import pytest

from memory_lite import signals
from regression import probe_pipeline as flow
from tests.test_intake import Local

QUOTE = "I prefer a hiking trail without stairs."
ASK = "Which hiking trail do I prefer?"


@pytest.mark.parametrize("offered", [True, False])
@pytest.mark.parametrize("pos", [0, 2])
def test_review_compared_with_manual_and_missed_without_repair(
    monkeypatch, pos, offered
):
    def score(name, vec):
        if name == "decline" or (name == "suggest" and not offered):
            return -0.7
        return 0.9

    monkeypatch.setattr(signals, "strength", score)
    notes = [
        "I like a strong wind on the sea.",
        "I like the smell of freshly baked bread.",
    ]
    notes.insert(pos, QUOTE)
    case = ("path", ASK, notes, pos, "A. Choice one\nB. Choice two", "A")
    row = flow.sample(Local(), case)
    topic, prompts, block, target, stats = row
    assert topic == "path" and target == "A"
    assert stats["offered"] == stats["withdrawals"] == int(offered)
    assert all(block not in q for q in prompts.values())
    assert prompts["none"] == ASK and QUOTE in prompts["given"]
    if offered:
        assert prompts["reviewed"] == prompts["plugin"]
    else:
        assert QUOTE not in prompts["reviewed"]


def test_identical_inputs_share_one_prediction_and_measures_do_not_conflate():
    sent = []

    def judge(text):
        sent.append(text)
        return "B" if "quote" in text else "A"

    joined = {
        "none": "question",
        "reviewed": "question + quote",
        "plugin": "question + quote",
        "given": "question + quote",
    }
    rows = [
        ("alpha", joined, "options", "B", {"offered": 1, "delivered": 1}),
        (
            "alpha",
            {**joined, "reviewed": "question"},
            "options",
            "B",
            {"offered": 1, "delivered": 0},
        ),
        (
            "beta",
            {**joined, "reviewed": "question"},
            "options",
            "A",
            {"offered": 0, "delivered": 0},
        ),
        ("beta", joined, "options", "A", {"offered": 1, "delivered": 1}),
    ]
    report = flow.evaluate(rows, judge)
    assert len(sent) == 8 and all(s.endswith("\n\noptions") for s in sent)
    assert report["total"]["helped"] == report["total"]["hurt"] == 1
    assert report["total"]["offered"] == 3
    assert report["total"]["reviewed"] == report["total"]["delivered"] == 2
    assert {k: v["questions"] for k, v in report["stages"].items()} == {
        "delivered": 2,
        "saved_only": 1,
        "not_saved": 1,
    }
