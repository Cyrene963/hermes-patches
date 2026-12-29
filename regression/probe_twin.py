"""Inspect real CLI payloads, tool availability, handoffs and local-only semantic requests."""

import argparse
import json
import tempfile
from pathlib import Path

from benchmark import invoke
from install import init
from memory_lite.routing import ASTRA, SOL
from memory_lite.store import Store
from regression.loopback import checkout, gateway_instance, idle

DRAFT = "按我的语气起草一条给同事的消息，接口已验收。"
FILE = "读取 fixture.txt，设计项目架构。"
CANARY = "SYNTHETIC_READ_ONLY_TEST_67502"


def added_text(content, question):
    """Measure the actual prefix or suffix for this exact synthetic question."""
    if isinstance(content, list):
        content = "\n\n".join(
            part["text"]
            for part in content
            if isinstance(part, dict) and part.get("type") in ("text", "input_text")
        )
    if content == question:
        return ""
    if content.startswith(question + "\n\n["):
        return content[len(question) :]
    if content.startswith("[") and content.endswith("\n\n" + question):
        return content.removesuffix(question)
    raise AssertionError("Unrecognized synthetic user content, cannot measure memo")


def verify(binary, encoder=None, count=False):
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
        FunctionCall,
        Message,
        Turn,
    )

    with (
        tempfile.TemporaryDirectory() as tmp,
        FakeResponsesServer(api_key="test-local") as server,
    ):
        assert server.base_url.startswith("http://127.0.0.1:")

        class Reply(server._server.RequestHandlerClass):
            protocol_version = "HTTP/1.0"

            def _render(self, step):
                if server.extra_read:
                    server.extra_read = False
                    super()._render(
                        Turn([FunctionCall("read_file", {"path": "fixture.txt"})])
                    )
                else:
                    super()._render(Turn([Message("MOCK_OK")]))

        server._server.RequestHandlerClass = Reply
        home = Path(tmp) / "profile"
        init(home)
        config = home / "config.yaml"
        config.write_text(
            config.read_text().replace(
                "model:\n", f"model:\n  base_url: {server.base_url}\n", 1
            )
            + "gateway:\n  unmanaged_idle_exit_seconds: 30\n"
        )
        db = Store(home)
        (home.parent / "fixture.txt").write_text(CANARY)
        for seed in (
            "我给同事写消息喜欢以进展开头，用两句短句。",
            "我给客户写邮件喜欢先表达谢意。",
            "我给客户的写作示例是谢谢，资料周五送达。",
            "以后发消息前先给我确认。",
            "我选方案时优先考虑容易回滚。",
        ):
            assert db.learn(seed)
        if encoder:
            (home / "plugin-data/memory_lite/encoder").symlink_to(
                encoder, target_is_directory=True
            )

        # Exercise a live gateway across separate CLI processes. The benchmark
        # separately covers reopening the same session after a clean shutdown.
        gateway = None
        questions = []

        def ask(text, *, challenge=False, resume=False):
            nonlocal gateway
            start = len(server.requests)
            server.extra_read = challenge
            invoke(binary, home, server.base_url, text, resume=resume)
            current = gateway_instance(home)
            if gateway is None:
                gateway = current
            assert current == gateway, "Test gateway changed during warm resume"
            records = server.requests[start:]
            assert len(records) == (2 if challenge else 1), (text, len(records))
            assert all("invalid" in r and r["invalid"] is None for r in records)
            questions.extend([text] * len(records))
            return [r["body"] for r in records]

        try:
            ask("星舟项目已完成接口联调，下一步做压力测试。")
            assert {"进度", "下一步"}.issubset({r["field"] for r in db.notes()})
            (resume,) = ask("继续上次的项目。先说上次做完了什么，再说下一步。")
            assert "压力测试" in str(resume["input"][-1]) and "接口联调" in str(
                resume["input"][-1]
            )
            assert resume["model"] == SOL
            drafted = ask(DRAFT, challenge=True)
            for req in drafted:
                assert not req.get("tools") and not req.get("tool_choice")
                wire = json.dumps(req["input"], ensure_ascii=False)
                assert "进展" in wire and "先交本人确认" in wire
                assert wire.index("先交本人确认") < wire.index(DRAFT)
                assert (
                    "压力测试" not in wire
                    and CANARY not in wire
                    and "表达谢意" not in wire
                )
            assert any(
                r.get("type") == "function_call_output" for r in drafted[-1]["input"]
            )
            files = ask(FILE, challenge=True, resume=True)
            assert all(
                r["model"] == ASTRA
                and any(t["name"] == "read_file" for t in r.get("tools", ()))
                for r in files
            )
            wire = json.dumps(files[-1]["input"], ensure_ascii=False)
            assert CANARY in wire and DRAFT in wire
            assert "先交本人确认" not in wire and "草稿写作要求" not in wire
            assert "容易回滚" in wire
            (more,) = ask("继续", resume=True)
            assert "压力测试" not in str(more["input"][-1])
            assert db.learn("云杉项目下一步准备演示。")
            (uncertain,) = ask("继续上次的项目")
            assert not uncertain.get("tools")
            item = str(uncertain["input"][-1])
            assert (
                "先确认" in item and "压力测试" not in item and "准备演示" not in item
            )
            if encoder:
                ask("请记住，我的自行车停在地下车库的蓝色门旁。")
                (semantic,) = ask("Where did I park my bike?")
                assert "蓝色门" in str(semantic["input"][-1])
                row = next(r for r in db.notes() if r["field"] == "个人记录")
                db.forget(row["name"], row["id"])
                (clean,) = ask("Where did I park my bike?", resume=True)
                assert "蓝色门" not in str(clean["input"])
            # Use the ordinary chat entry for the correction itself, then ask
            # in a new session so stored style cannot be confused with history.
            ask("更正，以后帮我回复客户时，开头先称呼对方，正文控制在两句。")
            (reply,) = ask("帮我回下客户，周五开始联调。")
            assert not reply.get("tools") and not reply.get("tool_choice")
            item = str(reply["input"][-1])
            assert (
                "先称呼对方" in item
                and "表达谢意" not in item
                and "进展开头" not in item
            )
            assert "资料周五送达" not in item
            (choice,) = ask("两个版本都能用，建议我选哪一个？")
            assert "容易回滚" in str(choice["input"][-1])
            (exception,) = ask("这次只考虑速度，两个方案怎么选？")
            assert "容易回滚" not in str(exception["input"][-1])
            (restored,) = ask("选什么好呢？")
            assert "容易回滚" in str(restored["input"][-1])
            report = db.report()
            assert sum(r["calls"] for r in report if r["kind"] == "main") == len(
                server.requests
            )
            assert not [r for r in report if r["kind"] == "aux"]
            result = {
                "requests": len(server.requests),
                "tools_blocked_for_draft": True,
                "tools_restored": True,
                "context_on_new_session": True,
                "same_gateway": True,
                "feedback_and_temporary_override": True,
                "conversation_before_project": True,
                "ambiguous_work_blocked": True,
                "different_audiences": True,
                "local_semantics": bool(encoder),
                "aux": 0,
            }
            if count:
                import tiktoken

                tokenizer = tiktoken.get_encoding("o200k_base")
                sizes = []
                for record, question in zip(server.requests, questions, strict=True):
                    user = next(
                        item
                        for item in reversed(record["body"]["input"])
                        if item.get("role") == "user"
                    )
                    block = added_text(user["content"], question)
                    sizes.append(len(tokenizer.encode_ordinary(block)))
                # The feedback turn and the new client draft both use a prefix.
                assert sizes[-5] > 0 and sizes[-4] > 0
                result["memo_text_tokens_est"] = sizes
            return result
        finally:
            idle(home)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes", type=Path, required=True)
    parser.add_argument("--encoder", type=Path)
    parser.add_argument("--estimate", action="store_true")
    opts = parser.parse_args()
    print(
        json.dumps(
            verify(
                checkout(opts.hermes),
                opts.encoder.resolve() if opts.encoder else None,
                opts.estimate,
            )
        )
    )
