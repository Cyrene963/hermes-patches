"""Synthetic fixture checks for the independent profile diagnostic."""

import json

import pytest

from regression import probe_personas as check
from tests.test_foresight import Ranking


def row(i, **changes):
    return {
        "persona_id": "first",
        "pref_type": "neutral_preferences",
        "sensitive_info": "False",
        "updated": "False",
        "who": "self",
        "user_query": f"Would I prefer notebook number {i}?",
        "preference": f"I like notebook number {i}.",
        **changes,
    }


def test_requires_the_pinned_metadata_file_before_parsing(tmp_path, monkeypatch):
    path = tmp_path / "sample.csv"
    path.write_text("persona_id,unknown\n", encoding="utf-8")
    with pytest.raises(ValueError, match="pinned"):
        list(check.read(path))
    with path.open("ab") as f:
        f.truncate(42426457)
    monkeypatch.setattr(check.csv, "DictReader", lambda *_: pytest.fail("parsed"))
    with pytest.raises(ValueError, match="pinned"):
        list(check.read(path))


@pytest.mark.parametrize(
    "change",
    [
        {"sensitive_info": "True"},
        {"sensitive_info": ""},
        {"updated": "True"},
        {"pref_type": "other"},
        {"who": "unknown"},
        {"user_query": ""},
    ],
)
def test_eligibility_does_not_require_any_answers_or_history(change):
    assert check.eligible(row(1))
    assert not check.eligible(row(1, **change))


def test_examples_keep_people_separate_and_never_import_control_text():
    rows = [row(i) for i in range(12)]
    rows.extend(
        [
            row(42, who="others", preference="This belongs to someone else."),
            row(13, updated="True"),
            row(14, sensitive_info="True"),
            row(15, preference=""),
            row(16, who="unknown"),
            row(17, persona_id="second"),
            row(18, persona_id="second"),
            row(18, persona_id="second"),
        ]
    )
    cases = list(check.examples(rows))
    assert cases == list(check.examples(iter(rows)))
    assert [c.owner for c in cases] == [True, True, False]
    assert len({c.question for c in cases}) == 3
    assert len({c.notes for c in cases}) == 1
    assert cases[2].question == rows[12]["user_query"] and cases[2].pos is None
    notes = cases[0].notes
    assert len(set(notes)) == len(notes) == 8
    assert set(notes) <= {r["preference"] for r in rows[:12]}
    for case in cases[:2]:
        assert any(
            r["user_query"] == case.question and r["preference"] == notes[case.pos]
            for r in rows[:12]
        )
        assert "notebook" not in repr(case)


def test_duplicate_facts_and_duplicate_questions_do_not_fill_a_deck():
    items = [row(0), row(0), row(1), row(2, preference=row(1)["preference"])]
    assert not list(check.examples(items))
    items.append(row(4, user_query=row(0)["user_query"]))
    owners = list(check.examples(items))
    assert len({ex.question for ex in owners}) == len(owners) == 2


def test_aggregate_covers_each_representation_and_checks_real_withdrawal():
    facts = (
        "I always choose unlined notebooks for sketching.",
        "My favourite pencil is the soft one.",
        "I prefer watercolours for scenery.",
    )
    prompt = "What sort of notebook should I get for sketching?"
    own = check.Example(True, prompt, facts, 0)
    # A deliberate mismatch distinguishes an unintended attachment from a hit.
    other = check.Example(False, "Which notebook should Kai buy?", facts, None)
    summary = check.aggregate(check.observe(Ranking(facts[0]), [own, other]))
    assert len(summary) == 4
    for kind in ("source", "criterion"):
        personal = summary[kind + "_owner"]
        assert personal["questions"] == personal["sent"] == personal["target"] == 1
        assert personal["after"] == personal["after_bytes"] == personal["extra"] == 0
        assert 0 < personal["bytes"] <= 640
        control = summary[kind + "_other"]
        assert control["questions"] == 1 and not control["target"]
        assert control["sent"] == control["extra"] == 1
    encoded = json.dumps(summary)
    assert "notebook" not in encoded and prompt not in encoded


def test_first_ranked_record_can_still_be_withheld_and_missing_ranks_are_distinct():
    from types import SimpleNamespace

    case = check.Example(True, "Which would I choose?", ("a", "b", "c"), 1)
    other = check.Example(False, "Which would they choose?", case.notes, None)
    trace = SimpleNamespace(dense=[1, 2, 3], scored=["b", "a"], scores=[-6.0, -6.0])
    assert check.stages(trace, case, ()) == {
        "ranked_any": 1,
        "vector_top32": 1,
        "vector_first": 0,
        "reranked": 1,
        "rank_first": 1,
        "first_not_sent": 1,
        "below_weak": 1,
    }
    assert check.stages(trace, other, (2,)) == {"ranked_any": 1}
    assert not check.stages(trace, case, (2,))["first_not_sent"]
    trace.scores[:] = [-5.0, -2.0]
    assert not check.stages(trace, case, ())["rank_first"]
    trace.scored.clear()
    trace.scores.clear()
    stats = check.stages(trace, case, ())
    assert stats["vector_top32"] and sum(stats.values()) == 1


def test_delivery_is_separate_from_rank_and_withdrawal_resets_trace(
    tmp_path, monkeypatch
):
    from memory_lite.encoder import LocalEncoder
    from tests.test_decisions import Enc

    # Trace gets the same candidates and logits used for the actual turn.
    monkeypatch.setattr(LocalEncoder, "passages", Enc.passages)
    monkeypatch.setattr(LocalEncoder, "nearest", Enc.nearest)
    monkeypatch.setattr(LocalEncoder, "rank", Enc.rank)
    model = check.Trace(tmp_path / "empty")
    model.state = "正常"
    notes = (
        "My first choice for rehearsal is the small studio.",
        "The notebooks are at home.",
        "I like to sketch in charcoal.",
    )
    case = check.Example(True, "Where do I prefer to rehearse?", notes, 0)
    seen = check.run_one(tmp_path, model, case, typed=False)
    assert seen["target"] == seen["rank_first"] == seen["vector_first"] == 1
    assert seen["reranked"] and not seen["first_not_sent"]
    assert notes[0] not in model.scored and model.scored
