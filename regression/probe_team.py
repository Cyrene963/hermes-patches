"""Official gateway and Hermes CLI. All identities, providers and messages are local fixtures."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from benchmark import invoke
from install import init
from memory_lite.sharing import principal
from memory_lite.store import Store
from regression.loopback import checkout, fake_login, sandbox


def verify(driver, server, home, binary, encoder=None):
    from tests.fakes.platforms._standin import wait_until

    assert driver.standin.api_base.startswith("http://127.0.0.1:")
    assert server.base_url.startswith("http://127.0.0.1:")
    owner, guest, third = driver.user_id, driver.other_user_id, "333"
    init(home)
    if encoder:
        (home / "plugin-data/memory_lite/encoder").symlink_to(
            encoder, target_is_directory=True
        )
    team = {"owner": "lin", "members": {"lin": owner, "mei": guest, "an": third}}
    config = home / "config.yaml"
    settings = {"team": team}
    text = config.read_text().replace(
        "model:\n", f"model:\n  base_url: {server.base_url}\n", 1
    )
    text = text.replace(
        "    memory_lite:\n",
        "    memory_lite:\n      settings: " + json.dumps(settings) + "\n",
        1,
    )
    text = text.replace("telegram: [file, terminal, todo]", "telegram: []")
    config.write_text(
        text + "platforms: " + json.dumps(driver.gateway_config()["platforms"]) + "\n"
    )
    fake_login(home)
    env = {
        **sandbox(binary, home),
        "HERMES_CODEX_BASE_URL": server.base_url,
        "HERMES_GATEWAY_EXTERNAL_SUPERVISOR": "1",
        **driver.gateway_env(),
        "TELEGRAM_ALLOWED_USERS": f"{owner},{guest},{third}",
    }
    env.pop("TELEGRAM_HOME_CHANNEL", None)
    proc = subprocess.Popen(
        [str(binary), "gateway", "run"],
        cwd=home.parent,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def wait(fn, what):
        def poll():
            if proc.poll() is not None:
                raise RuntimeError(f"Gateway exited during {what}")
            return fn()

        wait_until(poll, what, timeout=60)

    def submit(uid, msg, reply=None):
        index = len(server.requests)
        before = len(driver.visible(uid))
        # This upstream fixture classifies tool-free calls as auxiliary, even
        # for a chat. Inspect every HTTP body and the SDK check independently.
        expect = reply or "Fake title"
        driver.dm(msg, user_id=uid)
        try:
            wait(
                lambda: any(
                    expect in item.text for item in driver.visible(uid)[before:]
                ),
                expect,
            )
        except Exception:
            print(
                "failed at",
                index,
                "received",
                len(server.requests),
                "visible",
                [r.text[:65] for r in driver.visible(uid)[before:]],
            )
            raise
        if reply:
            assert len(server.requests) == index
            return
        assert len(server.requests) == index + 1
        request = server.requests[-1]["body"]
        assert not request.get("tools") and not request.get("tool_choice")
        # Check the entire history and system prompt as sent by Hermes, not
        # just the last user item. Nothing in this fixture shares these values.
        conversation = json.dumps(
            [request.get("instructions"), request["input"]], ensure_ascii=False
        )
        if uid != owner:
            assert "OWNER_ONLY" not in conversation and "接口私测" not in conversation
            assert "cuaderno violeta" not in conversation
            assert "星舟项目的数据库是 PostgreSQL" not in conversation
        if uid != guest:
            assert "星舟项目的数据库是 SQLite" not in conversation
            assert "蓝色门" not in conversation
        if uid == third:
            assert all(v not in conversation for v in ("DuckDB", "MariaDB", "Ginkgo"))
        return json.dumps(request["input"][-1], ensure_ascii=False)

    try:
        wait(driver.connected, "Telegram long polling")
        submit(owner, "/memo lang en", "English")
        submit(owner, "/memo save Guardo un cuaderno violeta.", "d1")
        submit(owner, "/memo source d1", "cuaderno violeta")
        submit(guest, "/memo source d1", "仅限本人")
        submit(third, "/memo lang en", "English")
        submit(third, "/memo search cuaderno", "private to the owner")
        submit(owner, "/memo pause", "paused")
        submit(owner, "/memo resume", "restored")
        submit(owner, "/memo lang zh", "简体中文")
        submit(third, "/memo lang zh", "简体中文")
        submit(owner, "/memo forget d1", "已撤回")
        submit(owner, "/memo source d1", "未找到")
        submit(owner, "/memo personal 个人安排 OWNER_ONLY", "已回读确认")
        submit(owner, "星舟项目的数据库是 PostgreSQL。")
        submit(guest, "星舟项目的数据库是 SQLite。")
        submit(owner, "银杏项目的数据库是 DuckDB。")
        submit(owner, "银杏项目的别名是 Ginkgo。")
        submit(owner, "银杏项目已完成接口私测，下一步整理资料。")
        assert "PostgreSQL" in submit(owner, "星舟项目的数据库是什么？")
        seen = submit(guest, "星舟项目的数据库是什么？")
        assert "SQLite" in seen and "PostgreSQL" not in seen
        assert "OWNER_ONLY" not in submit(guest, "个人安排是什么？")
        submit(owner, "/memo share 银杏 mei", "已共享当前版本")
        seen = submit(guest, "Ginkgo 项目的数据库是什么？")
        assert "共享资料" in seen and "DuckDB" in seen
        assert "整理资料" not in submit(guest, "银杏项目下一步做什么？")
        assert "DuckDB" not in submit(third, "银杏项目的数据库是什么？")
        submit(owner, "/memo unshare 银杏 mei", "已撤回")
        assert "DuckDB" not in submit(guest, "Ginkgo 项目的数据库是什么？")
        submit(owner, "/memo share 银杏 mei", "已共享当前版本")
        submit(owner, "更正，银杏项目的数据库改为 MariaDB。")
        seen = submit(guest, "Ginkgo 项目的数据库是什么？")
        assert "DuckDB" not in seen and "MariaDB" not in seen
        driver.dm("未获授权的发送者", user_id="444")
        driver.group("不允许群消息", mention=True)
        before = len(driver.visible(third))
        driver.dm("/sessions", user_id=third)
        driver.dm("/new", user_id=third)
        driver.dm("/memo share 星舟 lin", user_id=guest)
        wait(
            lambda: any("仅所有者" in row.text for row in driver.visible(guest)),
            "guest cannot publish",
        )
        assert len(driver.visible(third)) == before
        assert not driver.sends("444") and not driver.sends(driver.group_chat_id)
        if encoder:
            submit(
                guest, "/memo travel 旅行 自行车放在地下车库的蓝色门旁。", "已回读确认"
            )
            question = "Where did I park my bike?"
            assert "蓝色门" in submit(guest, question)
            assert "蓝色门" not in submit(owner, question)
            assert "蓝色门" not in submit(third, question)
        invoke(binary, home, server.base_url, "继续上次的项目")
        cli = server.main_requests()[-1]
        assert "整理资料" in str(cli["input"][-1]) and "SQLite" not in str(cli["input"])
        assert any(t["name"] == "read_file" for t in cli.get("tools", []))
        assert all("invalid" in r and r["invalid"] is None for r in server.requests), [
            r.get("invalid") for r in server.requests
        ]
        assert len(server.main_requests()) == 1
        main, other = Store(home), Store(home, member=principal(guest))
        assert all("SQLite" not in row["body"] for row in main.notes())
        assert all("OWNER_ONLY" not in row["body"] for row in other.notes())
        assert main.report() and other.report()
        return {
            "telegram_users": 3,
            "requests": len(server.requests),
            "private": True,
            "history_isolated": True,
            "share_revoke": True,
            "cli_handoff": True,
            "team_tools": False,
            "local_models": bool(encoder),
        }
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=50)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes", type=Path, required=True)
    parser.add_argument("--encoder", type=Path)
    args = parser.parse_args()
    binary = checkout(args.hermes)
    from tests.e2e.core.platforms._drv_telegram import TelegramDriver
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
        Message,
        Turn,
    )

    driver = TelegramDriver()
    driver.start()
    try:
        steps = [Turn([Message(f"MOCK_OK_{i:02d}")]) for i in range(24)]
        with (
            tempfile.TemporaryDirectory() as temp,
            FakeResponsesServer(steps, api_key="test-local") as server,
        ):
            server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
            result = verify(
                driver,
                server,
                Path(temp) / "profile",
                binary,
                args.encoder.resolve() if args.encoder else None,
            )
    finally:
        driver.stop()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
