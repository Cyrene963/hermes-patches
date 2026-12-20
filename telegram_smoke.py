"""Run the official gateway against local Telegram Bot API and Responses fixtures."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from install import Store, init
from memory_lite.routing import ASTRA, SOL
from regression.loopback import checkout, fake_login, sandbox

NOTE = "最小回归检查"


def verify(drv, server, home, binary):
    from tests.fakes.platforms._standin import wait_until

    init(home)
    assert drv.standin.api_base.startswith("http://127.0.0.1:")
    assert server.base_url.startswith("http://127.0.0.1:")
    config = home / "config.yaml"
    text = config.read_text().replace(
        "model:\n", f"model:\n  base_url: {server.base_url}\n", 1
    )
    platforms = json.dumps(drv.gateway_config()["platforms"])
    config.write_text(text + f"platforms: {platforms}\n")
    fake_login(home)
    env = {
        **sandbox(binary, home),
        "HERMES_CODEX_BASE_URL": server.base_url,
        "HERMES_GATEWAY_EXTERNAL_SUPERVISOR": "1",
        **drv.gateway_env(),
        "TELEGRAM_ALLOWED_USERS": drv.user_id,
    }
    env.pop("TELEGRAM_HOME_CHANNEL", None)
    # The fixture gets its own profile, transport and process. No live bot or service.
    proc = subprocess.Popen(
        [str(binary), "gateway", "run"],
        cwd=home.parent,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def wait(predicate, what):
        def status():
            if proc.poll() is not None:
                raise RuntimeError(
                    f"Gateway exited with status {proc.returncode} during {what}"
                )
            return predicate()

        wait_until(status, what, timeout=95)

    def reply(text):
        wait(lambda: any(text in item.text for item in drv.visible(drv.user_id)), text)

    try:
        wait(drv.connected, "Telegram long polling")
        drv.dm(f"/memo release 发布,发版 {NOTE}")
        reply("已回读确认")
        assert not server.main_requests(), "Command unexpectedly contacted the model"
        drv.dm("设计发布架构")
        reply("ASTRAREPLY")
        drv.dm("整理发布内容")
        reply("SOLREPLY")
        drv.dm("/memo stranger 发布 其他消息", user_id=drv.other_user_id)
        drv.group("发布架构设计", mention=True)
        # An owner reply is the synchronization point for the preceding updates.
        drv.dm("/memo list")
        reply(NOTE)
        assert not drv.sends(drv.other_user_id) and not drv.sends(drv.group_chat_id)
        assert len(Store(home).notes()) == 1
        mains = server.main_requests()
        assert [m["model"] for m in mains] == [ASTRA, SOL]
        assert [m["reasoning"]["effort"] for m in mains] == ["high", "medium"]
        for request in mains:
            assert json.dumps(request["input"], ensure_ascii=False).count(NOTE) == 1
            names = {tool.get("name") for tool in request["tools"]}
            assert "read_file" in names and "session_search" not in names
        assert not server.invalid_requests(), server.invalid_requests()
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
    parser.add_argument("--hermes", required=True, type=Path)
    binary = checkout(parser.parse_args().hermes)
    from tests.e2e.core.platforms._drv_telegram import TelegramDriver
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
        Message,
        Turn,
    )

    driver = TelegramDriver()
    driver.start()
    try:
        steps = [Turn([Message("ASTRAREPLY")]), Turn([Message("SOLREPLY")])]
        with (
            tempfile.TemporaryDirectory() as tmp,
            FakeResponsesServer(steps, api_key="test-local") as server,
        ):
            server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
            verify(driver, server, Path(tmp) / "profile", binary)
    finally:
        driver.stop()
    print(
        "PASS  Official gateway, Telegram polling, /memo, Astra to Sol, DM and group limits"
    )


if __name__ == "__main__":
    main()
