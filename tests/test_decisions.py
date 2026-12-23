"""Contract tests use deliberately scripted judgments, never report them as model quality."""

import json
from types import SimpleNamespace

import pytest

from memory_lite import Directory, Roster, decisions, library, reflection
from memory_lite.commands import manage_notes
from memory_lite.encoder import VECTOR
from memory_lite.routing import SOL
from memory_lite.store import Store

CHOICE = "做巡展时我没租卡车，和隔壁工作室拼车省下不少。"
RESULT = "到场以后才发现最后一箱少装了一块背板。"
COST = "后来碰到的反例是联运要额外等两天。"
ADVICE = "我对新同学说的只是初次布展最好先租车。"
HABIT = "我挑运输方式更看重能否准点送到。"
QUERY = "回头看看我的经验，假如由我决定明年的展品怎么走，我会怎么选？"


class Enc:
    state = "测试"

    def passages(self, items):
        return [VECTOR.pack(1, *([0] * 383)) for _ in items]

    def nearest(self, *_):
        return [(n, 0.99 - 0.01 * n) for n in range(1, 9)]

    def rank(self, _, items):
        return [getattr(self, "logit", 2.0)] * len(items)


class Judge:
    def __init__(self):
        self.calls = []
        self.data = None
        self.model = SOL

    def complete_structured(self, **kw):
        self.calls.append(kw)
        if isinstance(self.data, Exception):
            raise self.data
        return SimpleNamespace(
            provider="openai-codex", model=self.model, parsed=self.data
        )


@pytest.fixture()
def s(tmp_path, monkeypatch):
    store = Store(tmp_path, encoder=Enc(), assessor=Judge())
    return store


def record(s, text, kind, **meta):
    s.assessor.data = {"action": "propose", "kind": kind, "quote": text, **meta}
    return s.learn(text)


def select(s, mode, *quotes, question=QUERY, **extra):
    s.assessor.data = {"action": mode, "quotes": list(quotes), **extra}
    return s.plan(question)


def test_explicit_opt_in_and_no_automatic_overwrite(s):
    assert "read" in manage_notes(s, "deep")
    assert not record(s, HABIT, "criterion") and not s.assessor.calls
    assert "on" in manage_notes(s, "deep on")
    assert record(s, HABIT, "criterion") == "p1"
    assert not s.recall(QUERY)
    assert "p1" in manage_notes(s, "pending")
    assert "d1" in manage_notes(s, "accept p1")
    assert "d1" in manage_notes(s, "cases")
    assert HABIT in manage_notes(s, "source d1")
    assert not record(s, HABIT, "criterion")
    assert record(s, CHOICE, "choice") == "p2"
    assert "丢弃" in manage_notes(s, "reject p2")
    assert CHOICE not in manage_notes(s, "cases")
    with pytest.raises(ValueError):
        manage_notes(s, "accept p2")
    assert s.notes() == []


def test_role_separation_counterevidence_and_cascade(s):
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    assert record(s, RESULT, "outcome", link=1) == 2
    assert record(s, COST, "counterexample") == 3
    assert record(s, HABIT, "criterion") == 4
    assert record(s, ADVICE, "advice") == 5
    plan = select(s, "predict", CHOICE, RESULT, COST, HABIT)
    ctx = s.context(plan)
    assert all(
        q in ctx
        for q in (
            "d2→d1",
            "contrary evidence",
            "independent advice",
            CHOICE,
            COST,
            RESULT,
            HABIT,
        )
    )
    assert ADVICE not in ctx and CHOICE not in repr(plan) and len(ctx.encode()) <= 1536
    assert not s.context(select(s, "predict", ADVICE))
    assert ADVICE in s.context(select(s, "advice", ADVICE))
    assert "撤回" in manage_notes(s, "forget d1")
    assert not s.context(plan)
    assert RESULT not in manage_notes(s, "cases")
    assert "未找到" in manage_notes(s, "grep 最后一箱")
    assert "未找到" in manage_notes(s, "source d2")
    assert "未找到" in manage_notes(s, "forget d2")
    with s.connect() as db:
        assert len(library.read(db, [1, 2, 3, 4, 5])) == 3
        assert db.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == 3


def test_late_correction_and_knowledge_cutoff(s, monkeypatch):
    manage_notes(s, "deep auto")
    clock = ["2025-06-01"]
    monkeypatch.setattr(decisions, "today", lambda: clock[0])
    assert record(s, HABIT, "criterion") == 1
    older = s.plan(QUERY)
    clock[0] = "2025-06-15"
    edit = "2025-06-05 我就改了主意，东西保持完好更重要。"
    assert record(s, edit, "correction", link=1, effective="2025-06-05") == "p1"
    assert "d2" in manage_notes(s, "accept p1")
    assert not s.context(older)
    assert not s.context(select(s, "lookup", HABIT))
    assert edit in s.context(select(s, "lookup", edit))
    q = "截至2025-06-10我当时的标准是什么"
    then = select(s, "review", HABIT, as_of="2025-06-10", question=q)
    assert "As known" in s.context(then)
    assert not s.context(select(s, "review", edit, as_of="2025-06-10", question=q))
    later = select(
        s, "review", edit, retrospect="2025-06-10", question=q.replace("截至", "回看")
    )
    assert "Hindsight" in s.context(later)
    assert "失效" in manage_notes(s, "cases")
    manage_notes(s, "forget d2")
    assert not s.context(select(s, "review", HABIT))


def test_stale_write_learning_opt_out_and_revocation(s):
    manage_notes(s, "deep auto")
    s.assessor.data = {"action": "propose", "kind": "criterion", "quote": HABIT}
    plan = s.plan(HABIT)
    assert plan.statement
    manage_notes(s, "deep off")
    assert not s.commit(plan)
    manage_notes(s, "deep on")
    assert record(s, HABIT, "criterion") == "p1"
    manage_notes(s, "auto off")
    assert "p1" not in manage_notes(s, "pending")
    assert not record(s, CHOICE, "choice")
    manage_notes(s, "auto on")
    manage_notes(s, "deep auto")
    assert record(s, HABIT, "criterion")
    candidate = select(s, "challenge", HABIT)
    manage_notes(s, "forget a1")
    assert not s.context(candidate)
    assert not record(s, HABIT, "criterion")


@pytest.mark.parametrize(
    "reply",
    [
        None,
        42,
        {},
        {"action": "保存"},
        {"action": "lookup", "quotes": ["我编了一句话"]},
        {"action": "lookup", "quotes": ["拼车", "拼车"]},
        {"action": "lookup", "quotes": ["到"]},
        {"action": "lookup", "quotes": [False]},
        {"action": "lookup", "quotes": [CHOICE], "额外权限": True},
        {"action": "review", "as_of": "2025-05-27", "quotes": [CHOICE]},
        {"action": "review", "as_of": "2025-03-43", "quotes": [CHOICE]},
        {"action": "propose", "kind": "criterion", "quote": QUERY},
        {"action": "lookup", "quotes": [CHOICE] * 5},
        RuntimeError("fictional leaked content"),
    ],
)
def test_invalid_judgments_fail_quietly(s, reply, caplog):
    manage_notes(s, "save " + CHOICE)
    manage_notes(s, "deep on")
    s.assessor.data = reply
    assert not s.context(s.plan(QUERY))
    assert CHOICE not in caplog.text and "fictional" not in caplog.text
    assert "没有待核对" in manage_notes(s, "pending")
    assert "1/16" in manage_notes(s, "deep")


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "propose", "kind": "choice", "quote": "擅自改写成一套方案。"},
        {
            "action": "propose",
            "kind": "choice",
            "quote": CHOICE,
            "effective": "2024-10-10",
        },
        {"action": "propose", "kind": "outcome", "quote": CHOICE, "link": True},
        {"action": "propose", "kind": "correction", "quote": CHOICE, "link": 1},
        {"action": "propose", "kind": "advice", "quote": CHOICE, "link": 1},
        {"action": "propose", "kind": "管理员", "quote": CHOICE},
        {"action": "lookup", "quotes": [CHOICE]},
    ],
)
def test_invalid_statement_rejected(s, reply):
    manage_notes(s, "deep auto")
    s.assessor.data = reply
    assert not s.learn(CHOICE)
    assert not s.notes() and "0/100000" in s.status()


def test_guard_works_without_regex_specific_to_subject(s):
    manage_notes(s, "deep auto 3")
    assert record(s, CHOICE, "choice")
    assert s.assessor.calls[0]["max_tokens"] == 256
    assert s.assessor.calls[0]["model"] == SOL
    assert s.assessor.calls[0]["purpose"] == "personal_evidence"
    for q in (
        "不要查我的档案，告诉我今天的新闻",
        "这次不记住我的选择",
        "off the record, ignore this",
        "密码：this-is-fake",
    ):
        assert not s.context(s.plan(q))
    assert len(s.assessor.calls) == 1
    s.assessor.data = {"action": "propose", "kind": "fact", "quote": "没租卡车"}
    assert s.learn("我当时没租卡车是因为车库维修") == "p1"
    s.assessor.model = "different"
    assert not s.context(select(s, "lookup", CHOICE))
    assert CHOICE in s.context(select(s, "lookup", CHOICE))
    assert len(s.assessor.calls) == 3
    assert "3/3" in s.status()


def test_rate_limited_context_and_primary_only_mode(s):
    manage_notes(s, "save " + HABIT)
    assert HABIT in s.context(s.plan(QUERY))
    assert not s.assessor.calls
    s.encoder.logit = -0.5
    assert not s.context(s.plan("解释一下光合作用"))
    manage_notes(s, "deep on")
    s.assessor.data = {"action": "lookup", "quotes": [HABIT]}
    assert HABIT in s.context(s.plan("是哪个", previous="上次运输时的要求"))
    wire = json.loads(s.assessor.calls[-1]["input"][0]["text"])
    assert "上次运输" not in str(wire)
    assert "private.sqlite3" not in str(wire)
    manage_notes(s, "auto off")
    s.plan("是哪个", previous="密码：dummy")
    wire = json.loads(s.assessor.calls[-1]["input"][0]["text"])
    assert "dummy" not in str(wire)
    assert (
        "propose"
        not in s.assessor.calls[-1]["json_schema"]["properties"]["action"]["enum"]
    )
    with pytest.raises(ValueError):
        manage_notes(s, "deep auto 123")


def test_untouched_sources_and_role_policy(s):
    manage_notes(s, "save 实验用的设备分成三个盒子。")
    manage_notes(s, "save 组装用的设备分成三个盒子。")
    manage_notes(s, "deep on")
    assert not s.context(select(s, "lookup", "三个盒子"))
    assert "unknown" in s.context(select(s, "unknown"))
    assert not s.context(select(s, "skip"))
    with s.connect() as db:
        rows = library.read(db, [1, 2])
    rows[1] = dict(rows[1], speaker="other")
    packet, included = reflection.packet(
        QUERY,
        [library.Source(library.Hit(k), r) for k, r in rows.items()],
    )
    assert "实验用" not in packet and len(included) == 1


def test_native_commit_on_success_draft_isolation_and_once(tmp_path, monkeypatch):
    monkeypatch.setattr("memory_lite.bound", lambda _: "")
    d = Directory(tmp_path, Roster(), encoder=Enc(), assessor=Judge())
    s = d.local.store
    base = {"platform": "cli", "session_id": "private", "model": SOL}
    manage_notes(s, "deep auto")

    def turn(i, text, ok=True):
        args = {**base, "turn_id": str(i)}
        d.start_turn(**args, user_message=text)
        req = {
            "model": SOL,
            "input": [{"role": "user", "content": text}],
            "tools": [{"name": "send_message"}],
        }
        reply = d.rewrite(
            req, **args, provider="openai-codex", api_mode="codex_responses"
        )
        assert req["input"][0]["content"] == text
        blocked = d.tool("send_message", {}, **args)
        d.finish(**args, completed=ok, failed=not ok, turn_exit_reason="text_response")
        return (reply or {}).get("request", req), blocked

    s.assessor.data = {"action": "propose", "kind": "choice", "quote": CHOICE}
    turn(1, CHOICE, False)
    assert "0/100000" in s.status()
    turn(2, CHOICE)
    assert "d1" in manage_notes(s, "cases")
    s.assessor.data = {"action": "nudge", "quotes": [CHOICE]}
    for i, shown in ((3, True), (4, True), (5, False)):
        req, _ = turn(i, "我在为赶场犯愁。", ok=i != 3)
        assert (CHOICE in str(req)) == shown
    s.assessor.data = {"action": "draft", "quotes": [CHOICE]}
    req, block = turn(6, "为工作室草拟一份安排。")
    text = req["input"][0]["content"]
    assert (
        CHOICE in text
        and "No sending" in text
        and "tools" not in req
        and block["action"] == "block"
    )
    assert len(text.encode()) <= 700


def test_consequences_and_confirmed_exceptions_travel_with_prediction(s):
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    assert record(s, RESULT, "outcome", link=1) == 2
    assert record(s, COST, "counterexample", link=1) == "p1"
    assert "→ d1" in manage_notes(s, "pending")
    assert "d3" in manage_notes(s, "accept p1")
    assert "→ d1" in manage_notes(s, "cases")
    for quote in (CHOICE, COST, RESULT):
        plan = select(s, "predict", quote)
        assert plan.decision.ids == (1, 2, 3)
        assert all(text in s.context(plan) for text in (CHOICE, COST, RESULT))
    # The auxiliary model sees packet positions, never database IDs or paths.
    with s.connect() as db:
        rows = library.read(db, [1, 2, 3])
    wire, _ = reflection.packet(
        QUERY, [library.Source(library.Hit(k), rows[k]) for k in (3, 1, 2)]
    )
    entries = json.loads(wire)["sources"]
    assert entries[0]["link"] == entries[2]["link"] == 2
    assert "link" not in entries[1]
    manage_notes(s, "deep read")
    s.encoder.rank = lambda text, items: [
        4.0 if item == COST else -10.0 for item in items
    ]
    direct = s.plan(QUERY)
    assert direct.decision.ids == (1, 2, 3)
    assert CHOICE in s.context(direct) and RESULT in s.context(direct)
    manage_notes(s, "forget d1")
    assert not s.context(direct)
    assert COST not in manage_notes(s, "cases")


def test_missing_relatives_do_not_create_a_one_sided_prediction(s):
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    # The link number is relative to the packet order, not a database ID.
    s.encoder.rank = lambda q, rows: [4.0 if row == CHOICE else 1.0 for row in rows]
    for i in range(4):
        assert record(
            s, f"第{i + 1}次反馈：展品装车比预期更费时间。", "outcome", link=1
        )
    plan = select(s, "predict", CHOICE)
    assert plan.decision.mode == "incomplete"
    assert not plan.decision.ids and CHOICE not in s.context(plan)
    assert "Incomplete" in s.context(plan)
    # A specific lookup can still quote the original choice in isolation.
    assert CHOICE in s.context(select(s, "lookup", CHOICE))


def test_full_excerpts_do_not_fall_off_the_end_of_the_prompt(s):
    manage_notes(s, "deep auto")

    def long(i):
        return str(i) + "word " * 94 + "test"

    assert record(s, long(1), "choice")
    assert record(s, long(2), "outcome", link=1)
    assert record(s, long(3), "outcome", link=1)
    plan = select(s, "predict", long(1))
    assert not plan.decision.ids and long(1) not in s.context(plan)
    manage_notes(s, "deep read")
    plan = s.plan(QUERY)
    assert not plan.decision.ids and long(1) not in s.context(plan)
    assert "Incomplete" in s.context(plan)


def test_outcome_does_not_time_travel_with_its_parent(s, monkeypatch):
    manage_notes(s, "deep auto")
    clock = ["2025-02-01"]
    monkeypatch.setattr(decisions, "today", lambda: clock[0])
    assert record(s, CHOICE, "choice")
    clock[0] = "2025-02-14"
    happened = "2025-02-05 送到的时候背板裂了。"
    assert record(s, happened, "outcome", effective="2025-02-05", link=1)
    question = "What could I have known on 2025-02-07?"
    earlier = select(s, "review", CHOICE, question=question, as_of="2025-02-07")
    assert happened not in s.context(earlier)
    retrospective = select(
        s, "review", CHOICE, question=question, retrospect="2025-02-07"
    )
    assert happened in s.context(retrospective)
    assert CHOICE in s.context(earlier)


def test_correcting_advice_keeps_it_out_of_personal_predictions(s):
    manage_notes(s, "deep auto")
    assert record(s, ADVICE, "advice") == 1
    revision = "I actually advised first-time exhibitors to book a van."
    assert record(s, revision, "correction", link=1) == "p1"
    assert "d2" in manage_notes(s, "accept p1")
    assert not s.context(select(s, "predict", revision))
    assert revision in s.context(select(s, "advice", revision))
    manage_notes(s, "deep read")
    assert not s.context(s.plan(QUERY))
    manage_notes(s, "lang en")
    assert "Revises d1" in manage_notes(s, "cases")
    manage_notes(s, "forget d1")
    assert "Revises d1" not in manage_notes(s, "cases")
    assert revision in manage_notes(s, "source d2")
    assert not s.context(s.plan(QUERY))


def _linked(s, text, kind, parent, *, approved=False):
    with s.connect(write=True) as db:
        return decisions.record(
            db,
            decisions.Statement(kind, text, decisions.today(), parent, True),
            approved=approved,
        )


def test_corrected_choice_can_receive_new_results_but_not_the_old_ones(s):
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    assert _linked(s, RESULT, "outcome", 1) == 2
    assert _linked(s, "An updated account of the old result.", "correction", 2) == "p1"
    revision = "This time I decided to rent a van to travel independently."
    assert _linked(s, revision, "correction", 1) == "p2"
    assert "d3" in manage_notes(s, "accept p2")
    assert _linked(s, "Another correction to the old result.", "correction", 2) is None
    with pytest.raises(ValueError):
        manage_notes(s, "accept p1")
    response = "La camionnette est arrivée deux jours plus tôt."
    assert _linked(s, response, "outcome", 3) == 4
    plan = select(s, "predict", revision)
    assert plan.decision.ids == (3, 4)
    ctx = s.context(plan)
    assert response in ctx and CHOICE not in ctx and RESULT not in ctx
    manage_notes(s, "forget d1")
    assert response in manage_notes(s, "source d4")
    manage_notes(s, "forget d3")
    assert response not in manage_notes(s, "source d4")


@pytest.mark.parametrize("kind", ["outcome", "counterexample"])
def test_corrected_observation_remains_dependent_on_the_decision(s, kind):
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    assert _linked(s, RESULT, kind, 1, approved=True) == 2
    revision = "En realidad faltaban dos paneles en la última caja."
    assert _linked(s, revision, "correction", 2) == "p1"
    assert "d3" in manage_notes(s, "accept p1")
    plan = select(s, "predict", CHOICE)
    assert plan.decision.ids == (1, 3)
    assert revision in s.context(plan) and RESULT not in s.context(plan)
    with s.connect() as db:
        row = library.read(db, [3])[3]
        assert row["kind"] == kind and row["parent"] == 1
    manage_notes(s, "forget d1")
    assert revision not in manage_notes(s, "source d3")
    with s.connect() as db:
        assert db.execute("SELECT count(*) FROM decision_revisions").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == 0


def test_manual_save_clears_equivalent_pending_quotes_even_after_withdrawal(s):
    manage_notes(s, "deep on")
    text = "En el café del museo prefiero la mesa al fondo."
    assert record(s, text, "criterion") == "p1"
    assert not record(s, text.upper(), "fact")
    assert record(s, ADVICE, "advice") == "p2"
    assert "d1" in manage_notes(s, "save " + text.upper())
    assert text not in manage_notes(s, "pending")
    manage_notes(s, "forget d1")
    assert text not in manage_notes(s, "pending")
    assert ADVICE in manage_notes(s, "pending")
    with pytest.raises(ValueError):
        manage_notes(s, "accept p1")
    assert not record(s, text, "criterion")


def test_confirmed_import_clears_matching_proposals_only_after_verification(
    s, tmp_path
):
    from migration import import_archive as loader

    manage_notes(s, "deep on")
    assert record(s, CHOICE, "choice") == "p1"
    source = tmp_path / "new.txt"
    source.write_text(CHOICE, encoding="utf-8")
    receipt, _ = loader.read(source, "new", speaker="owner")
    source.write_text(CHOICE + "\n" + RESULT, encoding="utf-8")
    with pytest.raises(ValueError):
        loader.apply(s, source, "new", receipt, speaker="owner")
    assert CHOICE in manage_notes(s, "pending")
    source.write_text(CHOICE, encoding="utf-8")
    assert loader.apply(s, source, "new", receipt, speaker="owner")[1] == 1
    assert CHOICE not in manage_notes(s, "pending")
    manage_notes(s, "forget a1")
    assert CHOICE not in manage_notes(s, "pending")


def test_unrelated_damaged_pending_record_does_not_prevent_withdrawal(s):
    assert s.archive_entry(text=CHOICE) == 1
    with s.connect(write=True) as db:
        db.execute("INSERT INTO proposals(candidate) VALUES('incomplete')")
    manage_notes(s, "forget d1")
    assert CHOICE not in manage_notes(s, "source d1")
    with s.connect() as db:
        assert not db.execute("SELECT 1 FROM archive_vectors").fetchone()
        assert db.execute("SELECT count(*) FROM proposals").fetchone()[0] == 1


def test_two_amendments_preserve_role_and_do_not_revive_ancestors(s):
    manage_notes(s, "deep auto")
    assert record(s, HABIT, "criterion") == 1
    second = "Now the condition of the exhibits matters more than anything."
    final = "I choose the shipping method with the least risk of damage."
    assert _linked(s, second, "correction", 1) == "p1"
    manage_notes(s, "accept p1")
    assert _linked(s, final, "correction", 2) == "p2"
    manage_notes(s, "accept p2")
    assert _linked(s, COST, "counterexample", 3) == "p3"
    manage_notes(s, "accept p3")
    with s.connect() as db:
        r = library.read(db, [1, 2, 3, 4])
        assert [r[n]["kind"] for n in (1, 2, 3)] == ["criterion"] * 3
        assert [r[n]["revises"] for n in (1, 2, 3)] == [None, 1, 2]
        assert [decisions.available(r[n]) for n in r] == [False, False, True, True]
    manage_notes(s, "forget d2")
    plan = select(s, "predict", final)
    assert plan.decision.ids == (3, 4)
    manage_notes(s, "forget d3")
    assert not s.context(plan)
    assert not s.context(select(s, "predict", HABIT))
    with s.connect() as db:
        assert db.execute("SELECT count(*) FROM decision_revisions").fetchone()[0] == 0


@pytest.mark.parametrize(
    "veto",
    [
        {"action": "skip"},
        {"action": "skip", "quotes": [CHOICE]},
        {"action": "unknown", "quotes": [CHOICE]},
        {"action": "unknown", "quotes": "bad"},
        RuntimeError("synthetic timeout"),
    ],
)
def test_no_legacy_fallback_when_review_abstains_or_fails(s, veto):
    secret = "Teatro, fila siete."
    s.put("theatre", ["teatro"], secret)
    query = "No uses mis apuntes. Traduce teatro al francés."
    # The local rule alone cannot understand the Spanish instruction.
    assert secret in s.context(s.plan(query))
    manage_notes(s, "deep on")
    s.assessor.data = veto
    plan = s.plan(query)
    assert s.assessor.calls
    assert not plan.ids and not s.context(plan)
    assert not s.commit(plan)
    assert secret in s.recall("teatro")


def test_draft_with_no_personal_evidence_retains_tool_guard(s):
    manage_notes(s, "deep on")
    for result in ({"action": "draft"}, {"action": "draft", "quotes": []}):
        s.assessor.data = result
        plan = s.plan("Rédige une réponse très brève en mon nom.")
        assert plan.draft and not plan.ids
        assert not plan.decision or not plan.decision.ids
        assert "No sending" in s.context(plan)
    # A lookup without evidence still fails validation.
    assert not s.context(select(s, "lookup"))


def test_known_draft_cannot_be_learned_as_owner_habit(s):
    manage_notes(s, "deep auto")
    request = "帮我给客户起草一封邮件，说我从来不用纸笔。"
    assert not record(s, request, "fact")
    assert not s.assessor.calls
    assert "0/100000" in s.status()
    manage_notes(s, "save " + HABIT)
    assert not record(s, request, "fact")
    assert len(s.assessor.calls) == 1
    assert "1/100000" in s.status()


def test_silenced_nudge_does_not_reenable_tools_on_a_draft(tmp_path, monkeypatch):
    monkeypatch.setattr("memory_lite.bound", lambda _: "")
    d = Directory(tmp_path, Roster(), encoder=Enc(), assessor=Judge())
    store = d.local.store
    manage_notes(store, "save " + CHOICE)
    manage_notes(store, "deep on")
    store.assessor.data = {"action": "nudge", "quotes": [CHOICE]}

    def request(i, text):
        opts = {
            "platform": "cli",
            "session_id": "local",
            "model": SOL,
            "turn_id": str(i),
        }
        d.start_turn(**opts, user_message=text)
        req = {
            "model": SOL,
            "input": [{"role": "user", "content": text}],
            "tools": [{"name": "terminal"}],
        }
        response = d.rewrite(
            req, **opts, provider="openai-codex", api_mode="codex_responses"
        )
        blocked = d.tool("terminal", {}, **opts)
        d.finish(**opts, completed=True, turn_exit_reason="text_response")
        return (response or {}).get("request", req), blocked

    first, _ = request(1, "下一次巡展我在考虑交通问题。")
    assert CHOICE in str(first)
    repeated, blocked = request(2, "帮我给客户起草一封邮件，说明展品周二运到。")
    assert CHOICE not in str(repeated)
    assert "tools" not in repeated and blocked["action"] == "block"
    d = Directory(tmp_path, Roster(), encoder=Enc(), assessor=store.assessor)
    draft, blocked = request(3, "帮我给客户起草一封邮件，周五布展。")
    assert "tools" not in draft and blocked["action"] == "block"
    assert CHOICE not in str(draft)


def test_review_reservation_uses_one_utc_day_for_check_and_debit(s, monkeypatch):
    manage_notes(s, "deep on 1")
    with s.connect() as db:
        generation = db.execute("SELECT generation FROM preferences").fetchone()[0]
    times = iter(("2025-02-01", "2025-02-02"))
    monkeypatch.setattr(decisions, "today", lambda: next(times))
    assert decisions.reserve(s, generation)
    with s.connect() as db:
        assert tuple(db.execute("SELECT day,calls FROM assessments").fetchone()) == (
            "2025-02-01",
            1,
        )
    monkeypatch.setattr(decisions, "today", lambda: "2025-02-02")
    assert decisions.reserve(s, generation)
    assert not decisions.reserve(s, generation)


def test_one_budget_for_multiple_sessions_and_no_new_charge_when_paused(s):
    from concurrent.futures import ThreadPoolExecutor

    manage_notes(s, "deep auto 3")
    with s.connect() as db:
        generation = db.execute("SELECT generation FROM preferences").fetchone()[0]
    with ThreadPoolExecutor(max_workers=4) as pool:
        attempted = list(
            pool.map(lambda _: decisions.reserve(s, generation), range(10))
        )
    assert sum(attempted) == 3
    manage_notes(s, "lang en")
    for view in ("status", "deep"):
        text = manage_notes(s, view)
        assert "3/3" in text and "Read only until" in text
    manage_notes(s, "deep on 6")
    assert "Read only until" not in manage_notes(s, "status")
    manage_notes(s, "pause")
    with s.connect() as db:
        generation = db.execute("SELECT generation FROM preferences").fetchone()[0]
    assert not decisions.reserve(s, generation)
    assert "paused" in manage_notes(s, "deep")
    assert "3/6" in manage_notes(s, "status")


def test_automatic_status_separates_learning_recall_and_daily_limits(s):
    manage_notes(s, "deep on 1")
    manage_notes(s, "auto off")
    assert "自动学习已关闭" in manage_notes(s, "status")
    manage_notes(s, "lang en")
    assert "Learning disabled" in manage_notes(s, "deep")
    manage_notes(s, "auto on")
    assert "Learning disabled" not in manage_notes(s, "deep")
    manage_notes(s, "deep auto 1")
    # The final authorized call may finish, even though its reservation
    # has consumed the last slot. Later turns may only read until reset.
    assert record(s, HABIT, "criterion") == 1
    assert "Read only until" in manage_notes(s, "status")
    assert not record(s, CHOICE, "choice")
    assert len(s.assessor.calls) == 1
    manage_notes(s, "lang zh")
    assert "只读" in manage_notes(s, "deep")
    manage_notes(s, "deep off")
    assert "只读" not in manage_notes(s, "status")


def test_source_navigation_keeps_the_owner_in_control(s):
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    assert _linked(s, RESULT, "outcome", 1) == 2
    assert _linked(s, COST, "counterexample", 1, approved=True) == 3
    calls = len(s.assessor.calls)
    brief = manage_notes(s, "source d1")
    assert "选择" in brief and "结果 d2" in brief and "反例 d3" in brief
    assert RESULT not in brief and COST not in brief
    assert "结果 → d1" in manage_notes(s, "source d2")
    manage_notes(s, "lang en")
    brief = manage_notes(s, "source d1")
    assert "Choice" in brief and "Outcome d2" in brief and "Counterexample d3" in brief
    assert "Outcome → d1" in manage_notes(s, "source d2")
    assert "on this page" in manage_notes(s, "source d2 2")
    manage_notes(s, "forget d3")
    assert "Counterexample d3" not in manage_notes(s, "source d1")
    assert len(s.assessor.calls) == calls


def test_source_following_corrections_never_resurrects_old_results(s):
    manage_notes(s, "lang en")
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    assert _linked(s, RESULT, "outcome", 1) == 2
    assert (
        _linked(s, "Another result from the show.", "correction", 2, approved=True) == 3
    )
    before = manage_notes(s, "source d2")
    assert "Superseded" in before and "Replaced by d3" in before
    current = manage_notes(s, "source d3")
    assert "Revises d2" in current and "Outcome → d1" in current
    root = manage_notes(s, "source d1")
    assert "Outcome d2" not in root and "Outcome d3" in root
    manage_notes(s, "forget d3")
    assert "Outcome d2" not in manage_notes(s, "source d1")
    assert "Replaced by" not in manage_notes(s, "source d2")
    assert "Superseded" in manage_notes(s, "source d2")


def test_source_lists_only_recent_link_identifiers(s):
    manage_notes(s, "lang en")
    manage_notes(s, "deep auto")
    assert record(s, CHOICE, "choice") == 1
    for i in range(20):
        assert _linked(s, f"The result of the {i}th rehearsal.", "outcome", 1) == i + 2
    brief = manage_notes(s, "source d1")
    assert "Outcome d21" in brief and "Outcome d2 " not in brief
    assert brief.count("Outcome d") == 4 and "/memo cases" in brief
    assert "rehearsal" not in brief and len(brief) < 400


@pytest.mark.parametrize(
    "message",
    [
        "Which would I pick?",
        "前回はどちらにしましたか？",
        "ماذا اخترت؟",
        "Ո՞րն ընտրեցի",
        "ምን መረጥኩ፧",
    ],
)
def test_review_omits_impossible_writes_without_a_language_list(s, message):
    manage_notes(s, "deep auto")
    assert not record(s, message, "choice")
    (req,) = s.assessor.calls
    assert req["instructions"] == reflection.READ
    assert req["json_schema"] == reflection.schema(False)
    assert json.loads(req["input"][0]["text"])["current"] == message
    with pytest.raises(ValueError):
        reflection.parse(s.assessor.data, [], message, learning=True)
    assert not s.report()


def test_review_does_not_turn_punctuation_into_an_intent_classifier(s):
    manage_notes(s, "deep on")
    query = "¿Podrías recordar mi última elección"
    s.assessor.data = {"action": "unknown"}
    s.plan(query)
    assert s.assessor.calls[-1]["json_schema"] == reflection.schema(False)
    request = "Tell me what I chose last time"
    plan = s.plan(request)
    assert plan.decision.mode == "unknown" and not plan.statement
    assert s.assessor.calls[-1]["json_schema"] == reflection.schema(True)
    assert (
        record(
            s, "Anche con lo spazio limitato, scelgo materiali resistenti.", "criterion"
        )
        == "p1"
    )
    assert s.assessor.calls[-1]["json_schema"] == reflection.schema(True)
    assert len(s.assessor.calls) == 3
