"""Run the official gateway against local Telegram and model API fixtures."""

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from benchmark import invoke
from install import Store, init
from memory_lite.encoder import LocalEncoder
from memory_lite.policy import SOL, LocalChat
from regression.dialogue import MESSAGES, NEW, OLD, inspect
from regression.loopback import (
    SUGGESTION,
    archive_replies,
    checkout,
    fake_login,
    init_v21,
    sandbox,
    unsaved,
)

ARCHIVE_SOURCE = "Dejé el afinador de guitarra en el bolsillo exterior de la funda."
ARCHIVE_QUESTION = "Where did I put the guitar tuner?"
ARCHIVE_REPLIES = ("WITHNOTES", "WHILEPAUSED", "AFTERRESUME", "AFTERREMOVAL")


def archive_flow(drv, server, home, reply, *, encoder, local_chat=None):
    """Check real DM command handling, including history after an explicit withdrawal."""
    semantic = bool(encoder)
    source, question, detail = ARCHIVE_SOURCE, ARCHIVE_QUESTION, "bolsillo exterior"
    if encoder and not LocalEncoder(encoder).multilingual:
        source = "我的自行车停在地下车库的蓝色门旁。"
        question, detail = "Where did I park my bike?", "蓝色门旁"
    start = len(server.requests)

    if local_chat:
        from tests.fakes.providers.chat_variants import CText

        class ChatReply(server._server.RequestHandlerClass):
            def _render(self, step, stream):
                n = len(server.requests) - start
                if 1 <= n <= len(ARCHIVE_REPLIES):
                    step = CText(ARCHIVE_REPLIES[n - 1])
                super()._render(step, stream)

        server._server.RequestHandlerClass = ChatReply
    elif semantic:
        archive_replies(server, question)

    def command(line, expected):
        before = len(server.requests)
        previous = len(drv.visible(drv.user_id))
        drv.dm("/memo " + line)
        reply(expected, after=previous)
        assert len(server.requests) == before, "Management reached the provider"

    def ask(index, active):
        before = len(server.requests)
        drv.dm(question)
        reply(ARCHIVE_REPLIES[index])
        assert len(server.requests) == before + 1
        record = server.requests[-1]
        assert "invalid" in record and record["invalid"] is None
        body = record["body"]
        assert body["model"] == (local_chat.model if local_chat else SOL)
        items = body["messages" if local_chat else "input"]
        wire = json.dumps(items, ensure_ascii=False)
        last = json.dumps(items[-1], ensure_ascii=False)
        assert question in last
        attached = active and semantic
        assert wire.count(source) == int(attached)
        assert (source in last) == attached
        assert bool(body.get("tools")) == (not attached and not local_chat)

    command("lang en", "Command language")
    command("save " + source, "Quote saved as d1")
    drv.dm("/memo source d1", user_id=drv.other_user_id)
    drv.group("/memo source d1", mention=True)
    command("source d1", detail)
    command(
        "why " + question,
        "Archive read preview" if semantic else "No local encoder",
    )
    ask(0, True)
    if semantic:
        command("why", "/memo source d1")
        command("source d1 manual", "manual only")
        command("why", "No current receipt")
        command("source d1 restore", "existing memory settings")
    command("pause", "learning paused")
    ask(1, False)
    command("resume", "settings restored")
    ask(2, True)
    if semantic:
        command("why", "/memo source d1")
    command("forget d1", "Withdrawn from recall")
    if semantic:
        command("why", "No current receipt")
    ask(3, False)
    command(
        "cases choice Elegí la sala amplia a pesar del ruido.", "Choice saved as d2"
    )
    command("cases outcome d2 La grabación no se oía bien.", "Outcome saved as d3")
    command(
        "cases counterexample d2 小组讨论时，隔音比面积重要。",
        "Counterexample saved as d4",
    )
    command("source d2", "Counterexample d4")
    command(
        "cases correction d3 La grabación no tenía sonido.", "Correction for d3 pending"
    )
    command("pending", "no tenía sonido")
    command("accept p1", "Accepted d5")
    command("source d5", "Revises d3")
    command("forget d2", "Withdrawn from recall")
    command("source d5", "No matching record")
    approval = bool(encoder and not local_chat and LocalEncoder(encoder).multilingual)
    if approval:
        command("deep suggest", "Deep memory suggest")
        drv.dm(SUGGESTION)
        reply("THEATER")
        command("why", "Unsaved session suggestion")
        drv.dm("/memo pending", user_id=drv.other_user_id)
        drv.group("/memo pending", mention=True)
        offset = len(drv.visible(drv.user_id))
        command("pending", "butacas del pasillo")
        shown = " ".join(m.text for m in drv.visible(drv.user_id)[offset:])
        code = re.search(r"/memo accept (s[0-9a-f]{8})", shown)
        assert code
        unsaved(home)
        command("accept " + code[1], "Quote saved as d6")
        command("source d6", "butacas del pasillo")
        command("forget d6", "Withdrawn from recall")
    assert not drv.sends(drv.other_user_id) and not drv.sends(drv.group_chat_id)
    assert not server.invalid_requests()
    assert len(server.requests) == start + len(ARCHIVE_REPLIES) + int(approval)
    with Store(home).connect() as db:
        assert not db.execute("SELECT 1 FROM documents").fetchone()
        assert not db.execute("SELECT 1 FROM archive_vectors").fetchone()
    return {
        "additional_requests": len(ARCHIVE_REPLIES) + int(approval),
        "local_approval": approval,
        "command_requests": 0,
        "archive_receipts_checked": semantic,
        "linked_decision_and_revision": True,
        "english_commands": True,
        "automatic_attachments": [int(semantic), 0, int(semantic), 0],
        "withdrawn": True,
    }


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
    drv,
    server,
    home,
    binary,
    *,
    control=None,
    count=False,
    cross=False,
    encoder=None,
    archive_only=False,
    local_chat=None,
    creator=False,
):
    from tests.fakes.platforms._standin import wait_until

    if control:
        init_v21(control, home)
    else:
        init(home, local_chat=local_chat)
        if encoder:
            (home / "plugin-data/memory_lite/encoder").symlink_to(
                encoder, target_is_directory=True
            )
    assert drv.standin.api_base.startswith("http://127.0.0.1:")
    assert server.base_url.startswith("http://127.0.0.1:")
    config = home / "config.yaml"
    text = config.read_text()
    if local_chat:
        assert archive_only and local_chat.url == server.base_url
    else:
        text = text.replace("model:\n", f"model:\n  base_url: {server.base_url}\n", 1)
        fake_login(home)
    platforms = json.dumps(drv.gateway_config()["platforms"])
    config.write_text(text + f"platforms: {platforms}\n")
    env = {
        **sandbox(binary, home),
        **({} if local_chat else {"HERMES_CODEX_BASE_URL": server.base_url}),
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

    def reply(text, *, after=0):
        wait(
            lambda: any(text in item.text for item in drv.visible(drv.user_id)[after:]),
            text,
        )

    try:
        wait(drv.connected, "Telegram long polling")
        if creator:
            from regression import creator_session

            return {"creator": creator_session.run(drv, server, home, binary, reply)}
        if archive_only:
            return {
                "archive": archive_flow(
                    drv, server, home, reply, encoder=encoder, local_chat=local_chat
                )
            }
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
        if not control:
            result["archive"] = archive_flow(drv, server, home, reply, encoder=encoder)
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
    parser.add_argument(
        "--archive-only",
        action="store_true",
        help="Only check the personal archive in a live simulated DM",
    )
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
    parser.add_argument(
        "--local-chat",
        action="store_true",
        help="Test the text-only Chat Completions profile in the archive scenario",
    )
    parser.add_argument(
        "--creator",
        action="store_true",
        help="Trace a fictional journal across the CLI and a simulated DM",
    )
    args = parser.parse_args()
    if args.creator:
        if (
            args.archive_only
            or args.local_chat
            or not args.encoder
            or not LocalEncoder(args.encoder).multilingual
        ):
            parser.error(
                "Use --creator separately with --encoder and a multilingual runtime"
            )
        args.archive_only = True
    if args.local_chat:
        args.archive_only = True
    if args.archive_only and (args.handoff or args.estimate or args.control_v21):
        parser.error("Archive only runs separately from the legacy dialogue")
    if args.control_v21 and (args.handoff or args.encoder):
        parser.error("The 2.1 comparison covers only the shared 12-turn sequence")
    binary = checkout(args.hermes)
    from tests.e2e.core.platforms._drv_telegram import TelegramDriver
    from tests.fakes.providers.chat_variants import FakeChatVariantServer
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
        Message,
        Turn,
    )

    driver = TelegramDriver()
    driver.start()
    try:
        steps = [Turn([Message(f"TESTFINAL{i:02d}")]) for i in range(len(MESSAGES))]
        if args.archive_only:
            steps = []
        if args.handoff:
            steps.extend(
                Turn([Message(s)]) for s in ("MOCK_OK", "MOCK_OK", "HANDOFFDONE")
            )
        if args.creator:
            from regression import creator_session

            steps.extend(Turn([Message(s)]) for s in creator_session.REPLIES)
        elif not args.control_v21:
            steps.extend(Turn([Message(s)]) for s in ARCHIVE_REPLIES)
            if (
                args.encoder
                and not args.local_chat
                and LocalEncoder(args.encoder).multilingual
            ):
                steps.append(Turn([Message("THEATER")]))
        with (
            tempfile.TemporaryDirectory() as tmp,
            (
                FakeChatVariantServer()
                if args.local_chat
                else FakeResponsesServer(steps, api_key="test-local")
            ) as server,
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
                archive_only=args.archive_only,
                creator=args.creator,
                local_chat=LocalChat("fake-model", server.port)
                if args.local_chat
                else None,
                encoder=args.encoder.resolve() if args.encoder else None,
            )
    finally:
        driver.stop()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
