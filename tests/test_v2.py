import json

import pytest

import install
from memory_lite import preflight
from memory_lite.routing import ASTRA, SOL, choose
from memory_lite.store import MAX_BYTES, Store


@pytest.mark.parametrize(
    "brief,expected",
    [
        ("请帮我重新设计整个插件架构", ASTRA),
        ("彻底重构现有补丁项目", ASTRA),
        ("评审我们的技术路线", ASTRA),
        ("Review system architecture", ASTRA),
        ("跨服务故障排查", ASTRA),
        ("只要总结这份架构设计", SOL),
        ("请翻译架构决策记录", SOL),
        ("不要重构架构，修复拼写", SOL),
        ("修复一个测试", SOL),
        ("统计报错次数\n\n架构设计", SOL),
        ("Summarize the system design", SOL),
        ("整理文档", SOL),
    ],
)
def test_route(brief, expected):
    route = choose(brief)
    assert route.model == expected
    assert route.effort == ("high" if expected == ASTRA else "medium")


def test_profile_isolation(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    install.init(a)
    install.init(b)
    Store(a).put("db", ["数据库"], "PostgreSQL")
    assert Store(b).recall("数据库") is None
    with pytest.raises(ValueError):
        install.init(a)
    assert "PostgreSQL" in Store(a).recall("数据库")
    install.check(a)
    (a / "plugins/memory_lite/store.py").write_text("")
    with pytest.raises(ValueError):
        install.check(a)


def test_revision(tmp_path):
    db = Store(tmp_path)
    rev = db.put("release", ["发版", "发布"], "跑测试")
    assert db.put("release", ["发布", "发版"], "跑测试") == rev
    context = db.recall("发布")
    history = [{"role": "user", "content": "发版？\n" + context}]
    assert not db.recall("发版", history)
    with pytest.raises(ValueError):
        db.put("release", ["发版"], "不测试")
    new = db.put("release", ["发版"], "完整验收", replace=rev)
    assert new > rev
    assert "完整验收" in db.recall("发版", history)
    assert "跑测试" not in db.recall("发版")
    with pytest.raises(ValueError):
        db.forget("release", rev)
    db.forget("release", new)
    assert not db.recall("发版")


def test_resumed_user_history_uses_wire_copy(tmp_path):
    db = Store(tmp_path)
    version = db.put("release", ["发布"], "先跑测试")
    note = db.recall("发布")
    previous = {"role": "user", "content": "发布", "api_content": "发布\n\n" + note}
    assert db.recall("发布", [previous]) is None
    assert db.recall("发布", [{**previous, "role": "assistant"}]) == note
    assert db.recall("发布", [previous] + [{}] * 16) == note
    db.put("release", ["发布"], "先验收，再发布", replace=version)
    assert "先验收" in db.recall("发布", [previous])


def test_visible_history_may_differ_from_replayed_history(tmp_path):
    db = Store(tmp_path)
    db.put("release", ["发布"], "先跑测试")
    note = db.recall("发布")
    previous = {"role": "user", "content": note, "api_content": "只有原问题"}
    assert db.recall("发布", [previous]) == note
    assert db.recall("发布", [{**previous, "api_content": None}]) is None


@pytest.mark.parametrize(
    "bad",
    [
        "secret=example",
        "API_KEY: x",
        "password=test",
        "sk-example123456",
        "密码：测试",
        "a\nb",
        "长" * 129,
        "  ",
    ],
)
def test_sensitive(tmp_path, bad):
    with pytest.raises(ValueError):
        Store(tmp_path).put("small", ["demo"], bad)


def test_context_budget(tmp_path):
    db = Store(tmp_path)
    for n in range(10):
        db.put(f"test-{n}", ["项目"], "备忘" * 49 + str(n))
    db.put("short", ["项目"], "推荐", priority=2)
    db.put("duplicate", ["项目"], "推荐", priority=2)
    context = db.recall("看看这个项目")
    assert len(context.encode()) <= MAX_BYTES and len(context.splitlines()) <= 4
    assert context.count("推荐") == 1 and "推荐" in context.splitlines()[1]
    assert db.recall("其他") is None
    assert db.recall([{"type": "text", "text": "项目"}]) is None


def test_ascii(tmp_path):
    db = Store(tmp_path)
    db.put("git", ["Git"], "review")
    assert db.recall("GIT status")
    assert not db.recall("digit")


@pytest.mark.parametrize(
    "cmd,action",
    [
        ("git push -f origin demo", "block"),
        ("git push --force", "block"),
        ("git push --force-with-lease", None),
        ("git reset --hard HEAD", "approve"),
        ("rm -fr tmp", "approve"),
        ("rm --recursive --force tmp", "approve"),
        ("echo 'rm -rf' ", None),
        ("git status", None),
    ],
)
def test_tool_rules(cmd, action):
    decision = preflight("terminal", {"command": cmd})
    assert (decision or {}).get("action") == action
    assert not preflight("read_file", {"command": cmd})


def test_meter(tmp_path):
    db = Store(tmp_path)
    for _ in range(2):
        db.meter(
            "main",
            SOL,
            {
                "input_tokens": 8,
                "cache_read_tokens": 10,
                "prompt_tokens": 18,
                "output_tokens": 4,
                "reasoning_tokens": 3,
            },
        )
    db.meter("aux", "private label", None)
    rows = db.report()
    assert "private label" not in json.dumps(rows)
    assert rows[0]["missing"] == 1
    assert rows[1]["input"] == 36 and rows[1]["output"] == 8 and rows[1]["cached"] == 20


def test_no_overlay():
    for name in (
        "install.sh",
        "agent",
        "tools",
        "hermes_cli",
        "patches",
        "site-packages",
        "individual",
        "gateway",
    ):
        assert not (install.ROOT / name).exists()


def test_synthetic_config():
    text = (install.ROOT / "profile.yaml").read_text()
    assert "infinite" not in text and "persistent" not in text
    assert text.count("model: gpt-6.2-sol") >= 5


@pytest.mark.parametrize(
    "brief,expected",
    [
        ("这个需要 Astra 出马", ASTRA),
        ("不用 Astra，整理日常消息", SOL),
        ("请用GPT 6.3 Astra 审核代码", ASTRA),
        ("从架构层面重新设计", ASTRA),
        ("不要让 Astra 出马", SOL),
        ("翻译技术路线图", SOL),
    ],
)
def test_requested_model(brief, expected):
    assert choose(brief).model == expected


def test_concurrent_revisions(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    db = Store(tmp_path)
    old = db.put("release", ["发布"], "旧规则")

    def attempt(n):
        try:
            return db.put("release", ["发布"], f"更新{n}", replace=old)
        except ValueError:
            return None

    with ThreadPoolExecutor(4) as pool:
        outcomes = list(pool.map(attempt, range(4)))
    assert len([i for i in outcomes if i]) == 1
    assert len(db.notes()) == 1


def test_readback_failure_rolls_back(tmp_path):
    db = Store(tmp_path)
    old = db.put("release", ["发布"], "旧规则")
    with db.connect() as conn:
        conn.execute(
            "CREATE TRIGGER fault AFTER INSERT ON notes BEGIN UPDATE notes SET body='bad'; END;"
        )
    with pytest.raises(RuntimeError):
        db.put("release", ["发布"], "更新", replace=old)
    assert "旧规则" in db.recall("发布")


def test_managed_profile_directories(tmp_path, monkeypatch):
    home = tmp_path / "isolated"
    monkeypatch.setenv("HERMES_MANAGED", "local-trial")
    install.init(home)
    install.check(home)
    for name in ("cron", "sessions", "logs", "memories"):
        assert (home / name).is_dir()
        assert (home / name).stat().st_mode & 0o077 == 0
    (home / "sessions").rmdir()
    with pytest.raises(ValueError, match="sessions"):
        install.check(home)


def test_no_automatic_plugin_fetch(tmp_path):
    home = tmp_path / "isolated"
    install.init(home)
    config = (home / "config.yaml").read_text()
    assert "allow_lazy_installs: false" in config
    assert "enabled: [memory_lite]" in config
