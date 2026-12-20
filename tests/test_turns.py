from copy import deepcopy
from types import SimpleNamespace

import pytest

from memory_lite.compat import restore_annotations
from memory_lite.graph import HEADER
from memory_lite.routing import ASTRA, SOL, TurnRoutes
from memory_lite.store import Store
from memory_lite.wire import attach, legacy_spans

CTX = {"platform": "cli", "session_id": "one", "turn_id": "test", "model": SOL}
REQUEST = {"provider": "openai-codex", "api_mode": "codex_responses"}
SUCCESS = {
    "completed": True,
    "failed": False,
    "interrupted": False,
    "turn_exit_reason": "text_response(stop)",
}


def send(routes, text, *, model=SOL, **options):
    payload = {"model": model, "input": [{"role": "user", "content": text}]}
    out = routes.rewrite(payload, **{**CTX, **REQUEST, "model": model, **options})
    return out["request"] if out else payload


@pytest.mark.parametrize(
    "failure",
    [
        {"completed": False},
        {"failed": True},
        {"interrupted": True},
        {"turn_exit_reason": "budget_exhausted"},
        {"turn_exit_reason": "session_persistence_failed"},
        {"turn_exit_reason": ""},
        {"turn_id": "wrong"},
        {"platform": "other"},
    ],
)
def test_no_write_on_failed_or_mismatched_turn(tmp_path, failure):
    db = Store(tmp_path)
    turns = TurnRoutes(db)
    text = "我习惯用 VS Code 写代码。"
    turns.start(**CTX, message=text)
    send(turns, text)
    turns.finish(**{**CTX, **SUCCESS, **failure})
    assert not db.notes()


@pytest.mark.parametrize(
    "wrong", [{"provider": "custom"}, {"api_mode": "manual"}, {"turn_id": "other"}]
)
def test_no_learning_without_an_authorized_request(tmp_path, wrong):
    db = Store(tmp_path)
    turns = TurnRoutes(db)
    text = "我习惯用 VS Code 写代码。"
    turns.start(**CTX, message=text)
    send(turns, text, **wrong)
    turns.finish(**CTX, **SUCCESS)
    assert not db.notes()


def test_completion_commits_once_and_no_response_learning(tmp_path):
    db = Store(tmp_path)
    turns = TurnRoutes(db)
    text = "我习惯用 VS Code 写代码。"
    turns.start(**CTX, message=text)
    send(turns, text)
    assert not db.notes()
    for _ in range(2):
        turns.finish(
            **CTX, **SUCCESS, assistant_response="记住，测试项目的数据库是 PostgreSQL。"
        )
    assert len(db.notes()) == 1
    assert "VS Code" in db.recall("什么编辑器")
    assert not db.recall("测试项目的数据库")
    assert not turns._active


def test_invalidated_plan_never_replays_or_revives(tmp_path):
    db = Store(tmp_path)
    turns = TurnRoutes(db)
    n = db.put("release", ["发布"], "核对版本号")
    turns.start(**CTX, message="发布")
    assert "核对版本号" in str(send(turns, "发布"))
    Store(tmp_path).forget("release", n)
    assert "核对版本号" not in str(send(turns, "发布"))
    plan = db.plan("我偏好用英文回答。")
    db.learning(False)
    db.learning(True)
    db.commit(plan)
    assert not db.notes()


def test_legacy_stamps_vs_user_quotes_and_tool_output():
    block = HEADER + "\n[release@3] 旧规则"
    quote = "请解释下面这段\n\n" + block
    old = "发布\n\n" + block + "\n\n[Other context]"
    history = [
        {"role": "user", "content": "发布", "api_content": old},
        {"role": "user", "content": quote, "api_content": quote},
    ]
    spans = legacy_spans(history)
    assert len(spans) == 1 and "旧规则" not in str(spans)
    items = [
        {"role": "user", "content": [{"type": "input_text", "text": old}]},
        {"role": "user", "content": quote},
        {"role": "assistant", "content": old},
        {"type": "function_call_output", "output": old},
        {"role": "user", "content": [{"type": "input_text", "text": "发布"}]},
    ]
    before = deepcopy(items)
    result = attach(items, spans, "新规则")
    assert result[0]["content"][0]["text"] == "发布\n\n[Other context]"
    assert result[1:4] == items[1:4]
    assert result[4]["content"][-1]["text"] == "新规则"
    assert result == attach(result, spans, "新规则")
    assert items == before


@pytest.mark.parametrize("model", [ASTRA, SOL])
def test_manual_model_still_recalls_but_keeps_reasoning(tmp_path, model):
    db = Store(tmp_path)
    db.put("db", ["数据库"], "先备份")
    turns = TurnRoutes(db)
    ctx = {**CTX, "model": model}
    turns.start(**ctx, message="数据库架构设计")
    req = {
        "input": [{"type": "message", "role": "user", "content": "数据库架构设计"}],
        "reasoning": {"effort": "low"},
        "model": model,
    }
    body = turns.rewrite(req, **ctx, **REQUEST)["request"]
    assert body["model"] == model and body["reasoning"] == req["reasoning"]
    assert "先备份" in str(body) and "先备份" not in str(req)
    assert "db@" not in str(body)


def test_citations_preserved_and_sanitized_text_not_replaced():
    parts = [
        {
            "type": "output_text",
            "text": "One",
            "annotations": [{"type": "file_citation", "index": 1}],
        },
        {
            "type": "output_text",
            "text": "Two",
            "annotations": [{"type": "file_citation", "index": 3}],
        },
    ]
    original = {
        "model": ASTRA,
        "input": [{"type": "message", "role": "assistant", "content": parts}],
    }
    before = deepcopy(original)
    normalized = deepcopy(original)
    for p in normalized["input"][0]["content"]:
        del p["annotations"]
    normalized["input"][0]["content"][1]["text"] = "sanitized"
    result = restore_annotations(original, normalized)["input"][0]["content"]
    assert result[0] == parts[0]
    assert result[1] == {"type": "output_text", "text": "sanitized", "annotations": []}
    assert original == before


def test_transport_lease_respects_new_owner_and_cached_instances(monkeypatch):
    import sys
    from types import ModuleType

    from memory_lite.compat import register_replay_fix

    class Stock:
        def preflight_kwargs(self, value, **_):
            return deepcopy(value)

    class Other(Stock):
        pass

    registry = {"codex_responses": Stock}
    agent = ModuleType("agent")
    api = ModuleType("agent.transports")
    api.get_transport = lambda key: registry[key]()
    api.register_transport = registry.__setitem__
    codex = ModuleType("agent.transports.codex")
    codex.ResponsesApiTransport = Stock
    for mod in (agent, api, codex):
        monkeypatch.setitem(sys.modules, mod.__name__, mod)
    callbacks = []
    ctx = SimpleNamespace(on_unload=callbacks.append)
    assert register_replay_fix(ctx) == "adapted"
    assert register_replay_fix(ctx) == "other"
    cached = api.get_transport("codex_responses")
    req = {
        "model": SOL,
        "input": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "ok"}],
            }
        ],
    }
    assert "annotations" in str(cached.preflight_kwargs(req))
    assert "annotations" not in str(cached.preflight_kwargs({**req, "model": "other"}))
    registry["codex_responses"] = Other
    callbacks.pop()()
    assert registry["codex_responses"] is Other
    assert cached.preflight_kwargs(req) == req
    registry["codex_responses"] = Stock
    assert register_replay_fix(ctx) == "adapted"
    callbacks.pop()()
    assert registry["codex_responses"] is Stock


def test_current_user_can_quote_the_exact_old_wire_message():
    plain = "发布"
    wire = plain + "\n\n" + HEADER + "\n[trial@1] 先做验证"
    row = {"role": "user", "content": plain, "api_content": wire}
    quoted = {"role": "user", "content": wire}
    spans = legacy_spans([row])
    assert attach([quoted, quoted], spans, None) == [
        {"role": "user", "content": plain},
        quoted,
    ]
    assert not legacy_spans([row, quoted])


@pytest.mark.parametrize(
    "text,model",
    [
        ("不要用Sol，让Astra做架构设计", ASTRA),
        ("不需要sol，请用astra", ASTRA),
        ("不要让 Sol 参与，用 Astra 来做", ASTRA),
        ("不用重构，调用 Astra 评审方案", ASTRA),
        ("don't use Sol, use Astra to check the report", ASTRA),
        ("不用Astra，用Sol", SOL),
        ("不要用 GPT-6.3-Astra 设计架构", SOL),
        ("只要你帮我翻译一下架构设计", SOL),
        ("你好，先把下述架构设计归纳一下", SOL),
        ("翻译“请用 Astra 做架构设计”", SOL),
        ("帮我把「请用Astra」翻译成英文", SOL),
        ('please translate "please use Astra to review the architecture"', SOL),
        ("避免让 Astra 做架构设计", SOL),
        ("不要整理，只用 Astra 做架构设计", ASTRA),
    ],
)
def test_free_text_negations_and_quotes(text, model):
    from memory_lite.routing import choose

    assert choose(text).model == model
