"""The same apparent reply can hide a missing, stale or cross-session quote."""

import pytest

from memory_lite.policy import SOL
from regression import creator_session as session


def request(query, ids, *, history=(), tools=()):
    texts = session.passages()
    text = "\n".join([query, *(texts[k - 1] for k in ids)])
    return {
        "invalid": None,
        "body": {"model": SOL, "input": [*history, {"content": text}], "tools": tools},
    }


def test_verify_journal_on_the_actual_request():
    query = session.QUESTIONS["experience"]
    current = [2, 4, 5]
    assert (
        session.check_request(request(query, current), query, current, cli=True)
        == current
    )
    assert session.check_request(request(query, []), query, [], cli=False) == []
    with pytest.raises(AssertionError):
        session.check_request(request(query, [2, 3, 4]), query, current, cli=True)


@pytest.mark.parametrize(
    "ids", [[], [1], [2], [1, 2, 3, 4], [2, 2, 3, 4], [2, 3, 4, 5]]
)
def test_does_not_declare_a_partial_or_stale_result_a_recall(ids):
    query = session.QUESTIONS["experience"]
    with pytest.raises(AssertionError):
        session.check_request(request(query, ids), query, [2, 3, 4], cli=False)


def test_forecast_requires_the_complete_analogy_on_the_current_turn():
    query = session.QUESTIONS["choice"]
    expected = [2, 3, 4]
    good = request(query, expected)
    with pytest.raises(AssertionError):
        session.check_request(good, query, expected, cli=True)
    good["body"]["input"][-1]["content"] += "\n" + session.ANALOGY
    assert session.check_request(good, query, expected, cli=True) == expected
    for ids in ([], [1], [3], [1, 2, 3, 4]):
        partial = request(query, ids)
        partial["body"]["input"][-1]["content"] += "\n" + session.ANALOGY
        with pytest.raises(AssertionError):
            session.check_request(partial, query, expected, cli=True)


@pytest.mark.parametrize("field", ["instructions", "metadata"])
def test_previous_quote_or_analogy_outside_messages_is_still_a_leak(field):
    query = session.QUESTIONS["experience"]
    for old in (session.ANALOGY, *session.passages()):
        bad = request(query, [])
        bad["body"][field] = old
        with pytest.raises(AssertionError):
            session.check_request(bad, query, [], cli=False)


@pytest.mark.parametrize("cli", [True, False])
def test_separate_histories_and_tool_boundaries(cli):
    query = session.QUESTIONS["experience"]
    for old in ("FIRSTDM" if cli else "MOCK_OK", *session.passages()):
        with pytest.raises(AssertionError):
            session.check_request(request(query, [], history=[old]), query, [], cli=cli)
    ids = [2, 3, 4]
    with pytest.raises(AssertionError):
        session.check_request(request(query, ids, tools=["send"]), query, ids, cli=cli)
