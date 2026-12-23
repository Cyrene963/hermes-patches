"""Exact evidence and answer accounting when names are shared."""

from memory_lite import reflection
from regression import probe_namesakes as p
from tests.test_scale_probe import Trace


class Encoder(Trace):
    state = "正常"

    def rank(self, q, lines):
        self.scored.extend(lines)
        row = p.rows()[0]
        return [3.0 if text in (row["a"], row["b"]) else -9.0 for text in lines]


def test_two_people_are_different_from_one_and_from_no_evidence(tmp_path):
    row = p.rows()[0]
    counts, messages = p.check(tmp_path, 0, row, Encoder())
    assert len(counts) == len(messages) == 7
    assert counts["both.first"]["both"] == 1
    assert not counts["both.first"]["intended_only"]
    assert counts["only_b.first"]["other_only"] == 1
    assert counts["only_a.contrast"]["other_only"] == 1
    assert counts["both.ambiguous"]["both"] == 1
    assert all(c["bytes"] <= 640 and c["extra"] == 0 for c in counts.values())
    for key, answer in messages.items():
        assert answer.startswith(row[key.split(".")[1]])
        assert "\nA. " not in answer
    assert messages["both.first"].count(reflection.DIRECT) == 1


def test_answer_options_are_fixed_across_variants_and_not_part_of_retrieval():
    row = p.rows()[0]
    empty = {
        book + "." + q: row[q] for book, queries in p.BOOKS.items() for q in queries
    }
    prompts = list(p.ballots(0, row, empty))
    assert len(prompts) == 7 * (len(p.HEADERS) + 2)
    held = list(p.ballots(12, row, empty))
    assert len(held) == 7
    assert all(name == "as_is" for _, name, *_ in held)
    for case, question in empty.items():
        options = {
            (expected, rule, msg)
            for key, name, expected, rule, msg in prompts
            if key == case and name in p.HEADERS
        }
        assert len(options) == 1
        expected, rule, msg = options.pop()
        assert row["options"][0] in rule and row["options"][1] in rule
        assert msg == question
        frames = {
            name: (label, policy, text)
            for key, name, label, policy, text in prompts
            if key == case and name in ("first", "last")
        }
        assert frames == {
            name: (expected, policy, question) for name, policy in p.with_unknown(rule)
        }
        for name, index in (("last", -1), ("first", 1)):
            lines = frames[name][1].splitlines()
            assert lines.pop(index) == "X. Insufficient information"
            assert lines == rule.splitlines()
        if case.startswith("only") or case == "both.ambiguous":
            assert expected == "X"
        else:
            want = row["options"][0 if case == "both.first" else 1]
            assert f"{expected}. {want}" in rule


def test_answer_diagnostic_counts_abstention_and_wrong_person_separately():
    outputs = [
        {book + "." + q: row[q] for book, queries in p.BOOKS.items() for q in queries}
        for row in p.rows()
    ]
    counts = p.decisions(outputs, lambda rule, text: ("X", 4))
    assert set(counts) == {"test/as_is"} | {
        "dev/" + name for name in (*p.HEADERS, "first", "last")
    }
    for split in ("dev", "test"):
        d = counts[split + "/as_is"]
        assert d["both.ambiguous"]["right"] == d["only_b.first"]["right"] == 12
        assert d["both.first"]["right"] == d["both.first"]["said_wrong"] == 0
        assert d["both.first"]["unknown"] == 12
