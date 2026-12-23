"""One fictional journal shared by an official gateway and fresh CLI processes.

Only the local fixtures in telegram_smoke.py call this. The responses are
fixed markers. Test delivery, revisions and withdrawal, never grade those
markers as evidence of understanding or a prediction made by a real model.
"""

import json

from benchmark import invoke
from memory_lite.policy import SOL
from memory_lite.reflection import ANALOGY
from regression.loopback import archive_replies, unsaved
from regression.probe_creator import JOURNAL, QUESTIONS

REPLIES = ("FIRSTDM", "MOCK_OK", "MOCK_OK", "MOCK_OK", "REVISEDDM", "MOCK_OK", "LASTDM")
REVISION = "那期总播放没有增加，回访观众不少在开场就退出。"


def passages():
    book = [
        json.loads(line) for line in JOURNAL.read_text(encoding="utf-8").splitlines()
    ]
    assert [item["kind"] for item in book] == [
        "advice",
        "choice",
        "outcome",
        "counterexample",
    ]
    assert all(item["link"] == book[1]["locator"] for item in book[2:])
    return [row["excerpt"] for row in book] + [REVISION]


def check_request(record, query, expected, *, cli):
    """Check the entire wire for stale copies, then the current user item."""
    assert record["invalid"] is None
    body = record["body"]
    assert body["model"] == SOL
    full = json.dumps(body, ensure_ascii=False)
    last = json.dumps(body["input"][-1], ensure_ascii=False)
    assert query in last
    if cli:
        assert all(marker not in full for marker in REPLIES if marker != "MOCK_OK")
    else:
        assert "MOCK_OK" not in full
    ids = []
    for key, quote in enumerate(passages(), 1):
        count = full.count(quote)
        assert count == last.count(quote) and count <= 1
        if count:
            ids.append(key)
    # This pinned fixture has a positive example. An empty response may be
    # appropriate in other cases, but here it would hide a broken read path.
    assert ids == expected
    assert (
        full.count(ANALOGY) == last.count(ANALOGY) == int(query == QUESTIONS["choice"])
    )
    if ids:
        assert not body.get("tools")
    return ids


def run(drv, server, home, binary, reply):
    assert not server.requests and server.base_url.startswith("http://127.0.0.1:")
    archive_replies(server, "复用")
    seen = []

    def command(line, expected):
        previous = len(drv.visible(drv.user_id))
        drv.dm("/memo " + line)
        reply(expected, after=previous)
        assert len(server.requests) == len(seen)

    def ask(expected, *, cli=False, forecast=False):
        query = QUESTIONS["choice" if forecast else "experience"]
        marker = REPLIES[len(seen)]
        if cli:
            assert marker == "MOCK_OK"
            invoke(binary, home, server.base_url, query)
        else:
            previous = len(drv.visible(drv.user_id))
            drv.dm(query)
            reply(marker, after=previous)
        assert len(server.requests) == len(seen) + 1
        seen.append(check_request(server.requests[-1], query, expected, cli=cli))

    command("lang en", "Command language")
    advice, choice, result, exception, correction = passages()
    for i, (role, quote) in enumerate(
        [
            ("advice", advice),
            ("choice", choice),
            ("outcome d2", result),
            ("counterexample d2", exception),
        ],
        1,
    ):
        command(f"cases {role} {quote}", f"saved as d{i}")
    drv.dm("/memo source d2", user_id=drv.other_user_id)
    drv.group("/memo source d2", mention=True)
    ask([2, 3, 4])
    command("why", "d2, d3, d4")
    ask([2, 3, 4], cli=True)
    ask([2, 3, 4], cli=True, forecast=True)
    command("source d2 manual", "manual only")
    ask([], cli=True)
    command("source d2 restore", "existing memory settings")
    command("cases correction d3 " + correction, "Correction for d3 pending")
    command("accept p1", "Accepted d5")
    ask([2, 4, 5])
    command("why", "d2, d4, d5")
    command("forget d2", "Withdrawn from recall")
    ask([], cli=True)
    ask([])
    command("why", "No archive quotes")
    command("forget d1", "Withdrawn from recall")
    unsaved(home)
    assert len(seen) == len(REPLIES)
    assert not drv.sends(drv.other_user_id) and not drv.sends(drv.group_chat_id)
    assert not server.invalid_requests()
    return {
        "requests": len(seen),
        "command_requests": 0,
        "same_home": True,
        "history_separate": True,
        "manual_respected": True,
        "revision_replaced_original": True,
        "withdrawn_both": True,
        "ids_per_request": seen,
    }
