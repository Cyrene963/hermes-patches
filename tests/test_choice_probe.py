"""Check the benchmark's accounting without claiming a prediction was generated."""

from regression import probe_choices as probe
from regression.choice_transfer import OTHER_PRIORITY, TRANSFER


def test_transfer_labels_and_synthetic_roles_are_disjoint():
    keys = [k for k, *_ in probe.PAIRS + TRANSFER]
    assert len(keys) == len(set(keys)) == len(OTHER_PRIORITY)
    for key, query, a, b, neutral in probe.PAIRS + TRANSFER:
        texts = [a, b, neutral, OTHER_PRIORITY[key]]
        assert len(set(texts)) == len(texts)
        assert all(len(t.encode()) <= 480 and t not in query for t in texts)


def test_pair_retrieval_does_not_reward_wrong_priority_or_an_option_guess(monkeypatch):
    pairs = TRANSFER[:2]
    tasks = []
    for i, (key, q, a, b, neutral) in enumerate(pairs):
        distractor = OTHER_PRIORITY[key]
        other = pairs[1 - i][2]
        tasks.append((key, "?", "", q, False, "empty"))
        tasks.append((key, "A", "d1", q + "\n\n" + a, True, "owner"))
        tasks.append(
            (key, "B", "d1", q + "\n\n" + (b if i else distractor), bool(i), "owner")
        )
        tasks.append((key, "?", "", q + "\n\n" + other, True, "neutral"))
    metrics = probe.retrieval(tasks, pairs)
    assert metrics["both_owners"] == 1
    assert metrics["evidence_attached"] == 3
    assert metrics["other_topic_any"] == metrics["neutral_attached"] == 2
    assert metrics["wrong_priority_any"] == 1

    def scripted(_, text, instructions):
        # Even a correct guess must fail if the underlying passage is absent.
        return {"choice": "B", "source": "d1"}

    monkeypatch.setattr(probe, "answer", scripted)
    result = probe.run(tasks, None)
    assert result["pairs"] == 2 and result["pairs_both_correct"] == 0
    assert result["correct_option"] == 2 and result["correct_with_source"] == 1
    assert result["controls_unknown"] == result["neutral_unknown"] == 0
