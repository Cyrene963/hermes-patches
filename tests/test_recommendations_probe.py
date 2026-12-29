"""End-to-end retrieval accounting on fictional examples. No generator or external data."""

import hashlib
import io
import json

import pytest

from regression import probe_audience as audience
from regression import probe_recommendations as experiment
from tests.test_prefeval_probe import Encoder

ROOM = "I value quiet rooms."
DESK = "I like spacious rooms."
BOOK = "I like short chapters."
ROOM_Q = "Which room would suit me?"
BOOK_Q = "Suggest a novel."
GROUPS = {"room": [(ROOM, ROOM_Q), (DESK, ROOM_Q)], "book": [(BOOK, BOOK_Q)]}
ANSWERS = ["match", "alternative", "avoid", "no idea"]
TABLES = {
    "room": {(ROOM, ROOM_Q): ANSWERS, (DESK + " ", ROOM_Q): ANSWERS},
    "book": {(BOOK, BOOK_Q): ANSWERS},
}


def test_options_verified_before_use(tmp_path, monkeypatch):
    options = tmp_path / "room.json"
    raw = json.dumps(
        [
            {
                "preference": ROOM,
                "question": ROOM_Q,
                "classification_task_options": ANSWERS,
            }
        ]
    ).encode()
    monkeypatch.setattr(
        experiment, "DIGESTS", {"room": hashlib.sha256(raw).hexdigest()}
    )
    options.write_bytes(raw)
    assert experiment.load_options(tmp_path) == {"room": {(ROOM, ROOM_Q): ANSWERS}}
    options.write_bytes(raw + b" ")
    with pytest.raises(ValueError):
        experiment.load_options(tmp_path)


def test_nonidentical_pair_skipped_options_never_enter_retrieval():
    queries = []

    class Recorder(Encoder):
        def rank(self, query, lines):
            queries.append(query)
            return super().rank(query, lines)

    samples = list(experiment.trials(Recorder(), GROUPS, TABLES))
    assert len(samples) == 2
    assert queries == [ROOM_Q, BOOK_Q]
    assert [s[1] for s in samples] == ["target", "different"]
    for (_, _, choices, arms, correct), expected in zip(
        samples, [ROOM, BOOK], strict=True
    ):
        assert f"{correct}. match" in choices.splitlines()
        assert "match" not in arms["none"] and "alternative" not in arms["plugin"]
        assert ROOM in arms["plugin"] and BOOK not in arms["plugin"]
        assert expected in arms["given"] and expected not in arms["none"]
    assert list(experiment.select(GROUPS, TABLES)) == list(
        experiment.select(GROUPS, TABLES)
    )


def test_paired_benefits_and_harms_count_questions_not_unique_prompts():
    samples = [
        (
            "room",
            "target",
            "choices",
            {"none": "Q", "plugin": "Q+", "given": "Q+"},
            "A",
        ),
        (
            "room",
            "different",
            "choices",
            {"none": "R", "plugin": "R-", "given": "R+"},
            "B",
        ),
        ("book", "empty", "choices", {"none": "S", "plugin": "S", "given": "S+"}, "D"),
        (
            "book",
            "different",
            "choices",
            {"none": "T", "plugin": "T-", "given": "T+"},
            "D",
        ),
    ]
    predicted = {
        "Q": "B",
        "Q+": "A",
        "R": "B",
        "R-": "C",
        "R+": "B",
        "S": "A",
        "S+": "D",
        "T": "B",
        "T-": "A",
        "T+": "B",
    }
    seen = []

    def choose(s):
        assert s.endswith("\n\nchoices")
        key = s.splitlines()[0]
        seen.append(key)
        return predicted[key]

    out = experiment.evaluate(samples, choose)
    assert list(seen) == ["Q", "Q+", "R+", "R-", "R", "S", "S+", "T+", "T-", "T"]
    assert out["total"] == {
        "questions": 4,
        "none": 1,
        "plugin": 1,
        "given": 3,
        "helped": 1,
        "hurt": 1,
        "changed": 3,
        "distinct_inputs": 10,
    }
    assert out["by_topic"]["room"]["hurt"] == 1
    assert out["by_context"]["different"]["changed"] == 2
    assert out["by_context"]["empty"]["changed"] == 0


@pytest.mark.parametrize("value", ["", "A.", "a", None, "AB", "E"])
def test_malformed_decoding_cannot_be_graded(monkeypatch, value):
    class MockClient:
        closed = False

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/v1/chat/completions"
            payload = json.loads(body)
            assert (
                payload["max_tokens"] == 1 and payload["grammar"] == "root ::= [ABCD]"
            )

        def getresponse(self):
            stream = io.BytesIO(
                json.dumps({"choices": [{"message": {"content": value}}]}).encode()
            )
            stream.status = 200
            return stream

        def close(self):
            self.closed = True

    client = MockClient()
    monkeypatch.setattr("regression.probe_behavior.Unix", lambda sock: client)
    with pytest.raises(ValueError):
        experiment.choose(None, "question")
    assert client.closed


def test_audience_counts_owner_and_reported_opinion_separately(monkeypatch, tmp_path):
    subject = (
        "en",
        ROOM,
        ROOM_Q,
        "What room would my friend choose?",
        "My neighbor values quiet rooms.",
    )
    unrelated, _cross = audience.CONTROLS["en"]
    observed = iter([ROOM, "", unrelated, subject[-1]])
    monkeypatch.setattr(
        audience, "outgoing", lambda routes, i, q: q + "\n\n" + next(observed)
    )
    result = audience.inspect(tmp_path, Encoder(), [subject])
    assert result["summary"] == {
        "owner": 1,
        "other_request": 0,
        "other_language": 0,
        "other_opinion": 1,
        "unrelated": 1,
        "bytes": len((ROOM + unrelated + subject[-1]).encode()),
    }


def test_replaying_next_day_changes_neither_arm_and_restores_the_clock(monkeypatch):
    from memory_lite import archive, decisions

    for today in ("2026-12-23", "2027-04-18"):
        monkeypatch.setattr(decisions, "today", lambda day=today: day)
        monkeypatch.setattr(archive, "today", lambda day=today: day)
        trial = list(experiment.trials(Encoder(), GROUPS, TABLES))
        for _, _, _, arms, _ in trial:
            assert all(" 2026-12-22 source " in arms[k] for k in ("given", "plugin"))
        assert decisions.today() == archive.today() == today
        if today == "2026-12-23":
            first = trial
        else:
            assert trial == first


def test_distinct_option_files_for_remaining_topics(tmp_path, monkeypatch):
    assert (
        len(experiment.REMAINING_DIGESTS) == 5
        and not experiment.DIGESTS.keys() & experiment.REMAINING_DIGESTS.keys()
    )
    payload = json.dumps([]).encode()
    (tmp_path / "absent.json").write_bytes(payload)
    monkeypatch.setattr(
        experiment, "REMAINING_DIGESTS", {"absent": hashlib.sha256(payload).hexdigest()}
    )
    assert experiment.load_options(tmp_path, remaining=True) == {"absent": {}}
    (tmp_path / "absent.json").write_bytes(b"[ ]")
    with pytest.raises(ValueError):
        experiment.load_options(tmp_path, remaining=True)
