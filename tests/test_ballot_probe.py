"""The diagnostic selects one excerpt or abstains. It never sees a target label."""

import io
import json
from collections import Counter
from dataclasses import replace

import pytest

from regression import probe_ballot as ballot
from regression import probe_behavior as behavior


def test_positive_and_negative_cases_use_the_same_slots():
    start = list(ballot.development())
    exams = list(ballot.transfer())
    assert (len(start), len(exams)) == (68, 168)
    assert sum(row.target is not None for row in start) == 34
    assert all(len(row.options) == len(set(row.options)) == 3 for row in exams)
    assert Counter(row.target for row in exams) == {None: 120, 0: 16, 1: 16, 2: 16}
    assert {t.query for t in exams}.isdisjoint(t.query for t in start)
    for i in range(24):
        same, cross, other, story, reported, missing, absent = exams[i * 7 : i * 7 + 7]
        assert same.query == story.query == missing.query
        assert cross.query == reported.query == absent.query
        assert same.options == cross.options == other.options
        assert story.options == reported.options
        assert missing.options == absent.options
        assert same.options[same.target] not in missing.options + story.options


def test_pick_uses_only_the_records_and_question(monkeypatch):
    calls = []
    row = next(ballot.transfer())

    def record(sock, prompt, content, letters):
        calls.append((prompt, content, letters))
        return "X", 77

    monkeypatch.setattr(ballot, "one_letter", record)
    assert ballot.choose(None, "strict", row) == ("X", 77)
    ballot.choose(None, "strict", replace(row, group="unused", target=None))
    assert calls[0] == calls[1]
    _, content, letters = calls[0]
    data = json.loads(content)
    assert letters == "ABCX" and tuple(data["records"].values()) == row.options
    assert data["request"] == row.query
    assert set(data) == {"request", "records", "X"}


def test_wrong_passage_abstention_and_overuse_count_independently():
    options = ("a", "b")
    yes = ballot.Task("has", "ask", options, 0)
    no = replace(yes, group="missing", target=None)
    answers = iter("AXBAX")
    result = ballot.evaluate([yes, yes, yes, no, no], lambda r: (next(answers), 15))
    counts = result["total"]
    assert counts["cases"] == 5
    assert counts["hit"] == counts["wrong"] == counts["missed"] == 1
    assert counts["abstained"] == counts["false_positive"] == 1
    assert counts["prompt_tokens"] == 75
    for answer in ("", "C", "x", "AB", None):
        with pytest.raises(ValueError):
            ballot.evaluate([no], lambda r, answer=answer: (answer, 12))


def test_prompt_selected_before_running_transfer_cases():
    records = []

    def check(name, row):
        records.append(name)
        # Both variants see identical development questions. The first
        # makes too many mistakes. An all-abstain variant is less bad.
        return ("A" if name == "select" else "X", 7)

    result = ballot.compare(check)
    assert result["choice"] == "strict"
    assert records == ["select"] * 68 + ["strict"] * (68 + 168)
    summary = result["transfer"]["total"]
    assert summary["missed"] == 48 and summary["abstained"] == 120


@pytest.mark.parametrize(
    "n,out,good", [(91, 1, True), (1024, 1, False), (0, 1, False), (5, 2, False)]
)
def test_one_letter_decoder_enforces_the_output_limit(monkeypatch, n, out, good):
    class Client:
        closed = False

        def request(self, method, path, body, headers):
            msg = json.loads(body)
            assert msg["max_tokens"] == 1 and msg["grammar"] == "root ::= [AX]"
            assert msg["cache_prompt"] is False

        def getresponse(self):
            reply = {
                "choices": [{"message": {"content": "X"}}],
                "usage": {"prompt_tokens": n, "completion_tokens": out},
            }
            stream = io.BytesIO(json.dumps(reply).encode())
            stream.status = 200
            return stream

        def close(self):
            self.closed = True

    client = Client()
    monkeypatch.setattr(behavior, "Unix", lambda sock: client)
    if good:
        assert behavior.one_letter(None, "rule", "task", "AX") == ("X", 91)
    else:
        with pytest.raises(ValueError):
            behavior.one_letter(None, "rule", "task", "AX")
    assert client.closed
