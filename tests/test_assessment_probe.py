"""Verify the grader with explicit mock labels. No inference takes place."""

from collections import Counter

from memory_lite import decisions
from regression import probe_assessment as probe


def test_expected_actions_are_representable():
    cases = list(probe.examples())
    assert len({c.key for c in cases}) == len(cases) == 36
    assert Counter(c.expect for c in cases)["unknown"] == 10
    for c in cases:
        if c.expect in decisions.KINDS:
            expected = {"action": "propose", "quote": c.query, "kind": c.expect}
        else:
            expected = {
                "action": c.expect,
                "quotes": [c.sources[n - 1] for n in c.target],
            }
        assert probe.judge(c, expected) == (c.expect, True)
        assert probe.judge(c, {"action": "invented"}) == ("invalid", False)


def test_quotes_must_point_to_expected_sources_and_cover_the_full_statement():
    q = next(c for c in probe.examples() if c.expect == "predict" and c.target == (2,))
    assert probe.judge(q, {"action": "predict", "quotes": [q.sources[0]]}) == (
        "predict",
        False,
    )
    assert probe.judge(q, {"action": "lookup", "quotes": [q.sources[1]]}) == (
        "lookup",
        False,
    )
    assert probe.judge(q, {"action": "predict", "quotes": ["some other source"]}) == (
        "invalid",
        False,
    )
    q = next(c for c in probe.examples() if c.key == "cellar")
    assert probe.judge(
        q, {"action": "propose", "kind": "fact", "quote": "spare bicycle tires"}
    ) == ("fact", False)
    assert probe.judge(
        q, {"action": "propose", "kind": "fact", "quote": "I bought a bicycle."}
    ) == ("invalid", False)
