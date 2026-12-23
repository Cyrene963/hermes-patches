"""The independent privacy experiment must not change the deployed selector."""

from collections import Counter

from memory_lite import signals
from regression import fit_preferences as fit
from regression import probe_boundaries as p
from regression import probe_privacy


def test_disjoint_challenge_uses_other_people_and_file_tasks():
    examples, held = p.cases()
    assert len(examples) == len(held) == 30
    items = list(p.questions(held))
    assert Counter(label for _, label, _ in items) == dict.fromkeys(p.FIELDS, 30)
    prompts = {q for _, _, q in items}
    assert len(prompts) == 150
    assert len({r[0] for r in examples}) == 30
    assert len({s for r in examples for s in r[1:]}) == 150
    assert prompts.isdisjoint(s for r in examples for s in r[1:])
    assert prompts.isdisjoint(s for r in fit.privacy_examples() for s in r)
    assert prompts.isdisjoint(s for r in fit.speaker_examples() for s in r.values())
    assert prompts.isdisjoint(s for _, _, s in probe_privacy.examples())


def test_independent_projection_can_only_count_additional_vetoes(monkeypatch):
    class Encoder:
        def queries(self, phrases):
            return [(1.0, 0.0) if s == "No notes" else (0.0, 1.0) for s in phrases]

    monkeypatch.setattr(signals, "strength", lambda role, v: v[0])
    records = [
        ("challenge", "write", "No notes"),
        ("challenge", "ordinary", "What next?"),
    ]
    results = p.evaluate(Encoder(), {"weights": [-1.0, 0.4], "intercept": 0.0}, records)
    assert results["write"] == {"cases": 1, "original": 1, "expanded": 1}
    assert results["ordinary"] == {"cases": 1, "original": 0, "expanded": 1}
