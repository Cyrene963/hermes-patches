"""Run the official gateway against local Telegram Bot API and Responses fixtures."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from benchmark import invoke
from install import Store, init
from regression.dialogue import MESSAGES, NEW, OLD, inspect
from regression.loopback import checkout, fake_login, init_v21, sandbox


def handoff(drv, server, home, binary, reply):
    """A different CLI process shares only the private notebook with a live DM."""
    index = len(server.main_requests())
    invoke(binary, home, server.base_url, "Orion 正在用哪个数据库？")
    invoke(binary, home, server.base_url, "更正，星舟项目的数据库改为 DuckDB。")
    drv.dm("Orion 现在用什么数据库？")
    reply("HANDOFFDONE")
    assert not server.invalid_requests()
    assert len(server.requests) == index + 3
    query, update, dm = server.main_requests()[index:]
    assert all(r["model"] == "gpt-6.2-sol" for r in (query, update, dm))
    for first in (query, update):
        wire = json.dumps(first["input"], ensure_ascii=False)
        assert "TESTFINAL" not in wire and "pgBackRest" not in wire
    assert "MariaDB" in str(query["input"][-1])
    assert "MariaDB" not in str(update["input"][-1])
    assert "DuckDB" in str(dm["input"][-1]) and "MariaDB" not in str(dm["input"][-1])
    assert "MOCK_OK" not in str(dm["input"]) and "TESTFINAL" in str(dm["input"])
    return {
        "additional_requests": 3,
        "dm_to_cli": True,
        "cli_to_dm": True,
        "separate_history": True,
    }


def verify(
    drv, server, home, binary, *, control=None, count=False, cross=False, encoder=None
):
    from tests.fakes.platforms._standin import wait_until

    if control:
        init_v21(control, home)
    else:
        init(home)
        if encoder:
            (home / "plugin-data/memory_lite/encoder").symlink_to(
                encoder, target_is_directory=True
            )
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
        drv.dm(f"/memo release 发布,发版 {OLD}")
        reply("已回读确认")
        assert not server.main_requests(), "Command unexpectedly contacted the model"
        for i, message in enumerate(MESSAGES[:12] if control else MESSAGES):
            if i == 4:
                drv.dm(f"/memo replace release 1 发布,发版 {NEW}")
                reply("release@2")
            if i == 8:
                drv.dm("/memo forget release 2")
                reply("已从后续召回中删除")
            inbound = drv.dm(message)
            reply(f"TESTFINAL{i:02d}")
            if i == 1:
                drv.redeliver(inbound)
        drv.dm("/memo stranger 发布 其他消息", user_id=drv.other_user_id)
        drv.dm("红杉项目的数据库是 Other。", user_id=drv.other_user_id)
        drv.group("橡树项目的数据库是 Private。", mention=True)
        drv.dm("/memo list")
        reply("本页没有备忘" if control else "MariaDB")
        assert not drv.sends(drv.other_user_id) and not drv.sends(drv.group_chat_id)
        rows = Store(home).notes()
        if control:
            assert not rows
        else:
            assert len(rows) == 4
            assert {r["value"] for r in rows} == {
                "Orion",
                "MariaDB",
                "pgBackRest",
                "SQLite",
            }
        result = inspect(server, control=bool(control), count=count)
        if encoder:
            assert "向量 4/4" in Store(home).status()
            result["vectors"] = 4
        if cross:
            result["handoff"] = handoff(drv, server, home, binary, reply)
        return result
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
    parser.add_argument("--encoder", type=Path, help="Preverified Linux model runtime")
    parser.add_argument(
        "--handoff",
        action="store_true",
        help="Check both directions between CLI and a live gateway",
    )
    parser.add_argument(
        "--estimate",
        action="store_true",
        help="Count the first 12 inputs using tiktoken",
    )
    parser.add_argument(
        "--control-v21",
        type=Path,
        help="Trusted archive of 981339c for comparison only",
    )
    args = parser.parse_args()
    if args.control_v21 and (args.handoff or args.encoder):
        parser.error("The 2.1 comparison covers only the shared 12-turn sequence")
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
        steps = [Turn([Message(f"TESTFINAL{i:02d}")]) for i in range(len(MESSAGES))]
        if args.handoff:
            steps.extend(
                Turn([Message(s)]) for s in ("MOCK_OK", "MOCK_OK", "HANDOFFDONE")
            )
        with (
            tempfile.TemporaryDirectory() as tmp,
            FakeResponsesServer(steps, api_key="test-local") as server,
        ):
            server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
            result = verify(
                driver,
                server,
                Path(tmp) / "profile",
                binary,
                control=args.control_v21,
                count=args.estimate,
                cross=args.handoff,
                encoder=args.encoder.resolve() if args.encoder else None,
            )
    finally:
        driver.stop()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
