"""Only fictional utterances. No external corpus, weights or network for CI."""

import json

import pytest

from regression import probe_longmemeval as probe
from tests.test_scale_probe import Trace


class Model(Trace):
    state = "正常"


def example():
    return {
        "question_id": "change",
        "question_type": "knowledge-update",
        "question": "Which workshop should I join?",
        "answer": "I value the assistant's invented answer.",
        "haystack_dates": ["2022/01/01 (Sat) 10:30", "2022/01/02 (Sun) 09:30"],
        "haystack_sessions": [
            [
                {
                    "role": "user",
                    "content": "I value small groups.",
                    "has_answer": True,
                },
                {
                    "role": "assistant",
                    "content": "I value long trips.",
                    "has_answer": True,
                },
            ],
            [
                {
                    "role": "user",
                    "content": "I prefer soundproof rooms.",
                    "has_answer": True,
                }
            ],
        ],
    }


def test_receipt_tracks_only_user_turns_and_distinguishes_stale_evidence():
    model = Model()
    row = example()
    result = probe.measure(row, model)
    assert result["turns"] == result["marked"] == result["indexed"] == 2
    assert set(model.scored) == {"I value small groups.", "I prefer soundproof rooms."}
    assert result["dense_all"] == result["reranked_all"] == 1
    assert result["attached_any"] == result["earlier_only"] == 1
    assert result["attached_all"] == result["latest"] == 0
    assert 0 < result["bytes"] <= 640
    row["haystack_dates"].reverse()
    result = probe.measure(row, model)
    assert result["latest"] == 1 and not result["earlier_only"]


def test_incomplete_questions_never_count_partial_marks_as_answers():
    row = example()
    row["question_id"] += "_abs"
    result = probe.measure(row, Model())
    assert result["has_evidence"] == 1
    assert "latest" not in result
    assert "attached_any" not in result


def test_duplicate_fragments_and_rejected_inputs_keep_original_alignment():
    row = example()
    row["haystack_sessions"][0][0]["content"] = (
        "I value small groups.\nI value small groups."
    )
    row["haystack_sessions"][1][0]["content"] = (
        "I value details.\npassword: placeholder"
    )
    result = probe.measure(row, Model())
    assert result["turns"] == 2
    assert result["attached_marks"] == result["indexed"] == result["indexed_marks"] == 1
    assert result["duplicates"] == result["split"] == result["rejected"] == 1
    assert result["marked"] == 2
    assert result["earlier_only"] == 1


def test_split_preserves_scope_and_uses_the_fixed_snapshot(tmp_path):
    data = tmp_path / "rows.json"
    data.write_text(
        json.dumps(
            [
                example(),
                {**example(), "question_id": "different"},
                {
                    **example(),
                    "question_id": "omit",
                    "question_type": "single-session-assistant",
                },
            ],
            indent=4,
        )
    )
    assert set(probe.partition(data).values()) == {
        ("knowledge-update", "dev"),
        ("knowledge-update", "test"),
    }
    with pytest.raises(ValueError, match="pinned"):
        probe.verified(data)


def test_upper_limit_uses_distinct_turns_and_counts_utf8_bytes_including_metadata():
    row = example()
    origin = {1: (0, 0), 2: (1, 0), 3: (1, 0), 4: (0, 1)}
    quotes = {1: "字" * 115, 2: "λ" * 119, 3: "a", 4: "b"}
    observed = probe.capacity(row, origin, quotes, set(quotes.values()) - {"a"})
    assert observed == {
        "fit_640_marks": 1,
        "fit_640_all": 0,
        "fit_1536_marks": 2,
        "fit_1536_all": 1,
    }
    more = probe.capacity(row, origin, quotes, set(quotes.values()))
    assert more["fit_640_marks"] == 2 and more["fit_640_all"] == 1
    assert more["fit_1536_marks"] == 2
    remaining = (
        640 - len(probe.DIRECT.encode()) - 2 * len("\nd1 2022-01-01 source · ".encode())
    )
    quotes = {1: "x" * (remaining - 1), 2: "y"}
    origin = {k: origin[k] for k in quotes}
    assert probe.capacity(row, origin, quotes, set(quotes.values()))["fit_640_all"]
    quotes[2] = "文"
    assert not probe.capacity(row, origin, quotes, set(quotes.values()))["fit_640_all"]


def test_withdrawal_control_preserves_baseline_and_clears_all_marked_fragments():
    row = example()
    row["haystack_sessions"][0][0]["content"] += "\nI need natural light."
    row["haystack_sessions"][1].append(
        {"role": "user", "content": "I have a red book."}
    )
    base = probe.measure(row, Model())
    model = Model()
    after = probe.measure(row, model, withdraw=True)
    assert dict(after) | dict(base) == after
    assert after["withdrawn_sources"] == 3
    assert after["withdrawals"] == 1 and after["after_withdrawal_bytes"] >= 0
    assert not after["after_withdrawal_any"]
    assert model.scored == ["I have a red book."]
    row["question_id"] += "_abs"
    assert "withdrawals" not in probe.measure(row, Model(), withdraw=True)
