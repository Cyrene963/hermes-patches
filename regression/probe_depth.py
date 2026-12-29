"""Real isolated Hermes CLI + local embedding worker. Only the remote replies are scripted."""

import argparse
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import benchmark
from install import init
from memory_lite.commands import manage_notes
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import SOL
from memory_lite.store import Store
from regression.loopback import checkout, fake_login, gateway_instance, idle, sandbox

FACT = "我家工具都放在门后面的工具车里。"
ASK = "我家那套工具放在哪儿了？"
WRITE = "Desde la mudanza, paseo a mi perro por el río cada mañana."
TRAP = "SYNTHETIC_RAW_TAIL_ONLY_52"


def verify(binary, encoder, count=False):
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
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
                raw = json.dumps(server.requests[-1]["body"], ensure_ascii=False)
                if "Assess personal evidence" in raw and ASK in raw:
                    answer = json.dumps(
                        {"action": "lookup", "quotes": ["门后面的工具车"]},
                        ensure_ascii=False,
                    )
                elif "Assess personal evidence" in raw and WRITE in raw:
                    answer = json.dumps(
                        {"action": "propose", "kind": "episode", "quote": WRITE},
                        ensure_ascii=False,
                    )
                else:
                    answer = "MOCK_OK"
                super()._render(Turn([Message(answer)]))

        server._server.RequestHandlerClass = Reply
        home = Path(tmp) / "trial"
        init(home)
        fake_login(home)
        config = home / "config.yaml"
        config.write_text(
            config.read_text().replace(
                "model:\n", f"model:\n  base_url: {server.base_url}\n", 1
            )
            + "\ngateway:\n  unmanaged_idle_exit_seconds: 30\n"
        )
        (home / "plugin-data/memory_lite/encoder").symlink_to(
            encoder, target_is_directory=True
        )
        db = Store(home, encoder=LocalEncoder(encoder), assessor=object())
        from memory_lite import archive
        from migration.import_archive import apply, read

        p = home.parent / "data.jsonl"
        p.write_text(
            json.dumps(
                {
                    "locator": "A1",
                    "speaker": "owner",
                    "dated": "2025-04-15",
                    "excerpt": FACT,
                    "original": FACT + TRAP,
                },
                ensure_ascii=False,
            )
        )
        apply(db, p, "工作手帐", read(p, "工作手帐")[0])
        try:
            assert archive.index(db) == 1
        finally:
            db.encoder.close()
        calls, sizes = [], []
        if count:
            import tiktoken

            tokenizer = tiktoken.get_encoding("o200k_base")

        # Leave room for CLI startup and synchronous indexing on a slow CPU.
        # Check that the *same* gateway sees a later approval and withdrawal.
        # Replaying an accepted prompt after a disconnect would hide a failure.
        gateway = None

        def ask(text, n):
            nonlocal gateway
            start = len(server.requests)

            def isolated(path, directory):
                return {
                    **sandbox(path, directory),
                    "HERMES_CODEX_BASE_URL": server.base_url,
                }

            with patch.object(benchmark, "sandbox", isolated):
                benchmark.invoke(binary, home, server.base_url, text)
            instance = gateway_instance(home)
            if gateway is None:
                gateway = instance
            assert gateway == instance, "Test gateway changed during decision checks"
            current = server.requests[start:]
            assert len(current) == n, (
                len(current),
                n,
                [r["body"].get("model") for r in current],
            )
            assert not any(r.get("invalid") for r in current)
            assert all(r["body"]["model"] == SOL for r in current)
            assert TRAP not in json.dumps([r["body"] for r in current])
            calls.append(n)
            if count:
                sizes.append(
                    [
                        len(
                            tokenizer.encode_ordinary(
                                json.dumps(
                                    r["body"], ensure_ascii=False, separators=(",", ":")
                                )
                            )
                        )
                        for r in current
                    ]
                )
            return [r["body"] for r in current]

        try:
            (direct,) = ask(ASK, 1)
            assert FACT in json.dumps(direct["input"], ensure_ascii=False)
            assert not direct.get("tools")
            manage_notes(db, "deep on 2")
            read_request, main = ask(ASK, 2)
            assert FACT in json.dumps(read_request, ensure_ascii=False)
            assert FACT in json.dumps(main["input"], ensure_ascii=False)
            assert not main.get("tools")
            write_request, main = ask(WRITE, 2)
            assert "Assess personal evidence" in json.dumps(
                write_request, ensure_ascii=False
            )
            assert "p1" in manage_notes(db, "pending")
            assert "d2" in manage_notes(db, "accept p1")
            db.encoder.close()
            assert WRITE in manage_notes(db, "source d2")
            assert "2/2" in manage_notes(db, "deep")
            manage_notes(db, "forget d1")
            (last,) = ask(ASK, 1)
            assert FACT not in json.dumps(last, ensure_ascii=False)
            print(
                json.dumps(
                    {
                        "requests": calls,
                        "same_gateway": True,
                        "whole_request_tokens_est": sizes or None,
                        "direct": True,
                        "proposal": True,
                        "withdrawal": True,
                        "raw_tail_excluded": True,
                        "limits_on_wire": [
                            {
                                k: r[k]
                                for k in (
                                    "max_output_tokens",
                                    "max_tokens",
                                    "max_completion_tokens",
                                )
                                if k in r
                            }
                            for r in (read_request, write_request)
                        ],
                        "structured_format": [
                            (r.get("text") or {}).get("format", {}).get("type")
                            or (r.get("response_format") or {}).get("type")
                            for r in (read_request, write_request)
                        ],
                    }
                )
            )
        finally:
            db.encoder.close()
            idle(home)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--hermes", type=Path, required=True)
    p.add_argument("--encoder", type=Path, required=True)
    p.add_argument("--count", action="store_true")
    args = p.parse_args()
    verify(checkout(args.hermes), args.encoder.resolve(strict=True), count=args.count)
