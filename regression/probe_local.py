"""Exercise text-only local inference through the official CLI without signing in.

Only the model server is a fixture. Verify the actual Chat Completions request,
then resume after withdrawal and check both current and historical messages.
Optionally replay only the first turn with and without its evidence in llama.cpp.
"""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from install import init
from memory_lite.encoder import LocalEncoder
from memory_lite.policy import LocalChat
from memory_lite.store import Store
from regression.loopback import checkout, idle, sandbox


def compare(server, model, messages, raw):
    """Only the final message changes. Both inputs retain Hermes' system prompt."""
    from regression.probe_behavior import Unix, generator

    assert messages[-1]["role"] == "user"
    assert messages[-1]["content"].startswith(raw + "\n\n")
    stripped = [*messages[:-1], {**messages[-1], "content": raw}]
    result = {}
    with generator(server, model, context=8192) as path:
        for arm, conversation in (("without", stripped), ("with", messages)):
            client = Unix(path)
            request = {
                "messages": conversation,
                "temperature": 0,
                "seed": 42,
                "max_tokens": 96,
                "cache_prompt": False,
                "stream": False,
            }
            try:
                client.request(
                    "POST",
                    "/v1/chat/completions",
                    json.dumps(request),
                    {"Content-Type": "application/json"},
                )
                client.sock.settimeout(420)
                response = client.getresponse()
                if response.status != 200:
                    raise RuntimeError(f"Generator HTTP {response.status}")
                data = json.load(response)
                result[arm] = {
                    "prompt_tokens": data["usage"]["prompt_tokens"],
                    "answer": data["choices"][0]["message"]["content"],
                    "stop": data["choices"][0]["finish_reason"],
                }
            finally:
                client.close()
    return result


def verify(binary, runtime=None, *, replay=None):
    from tests.fakes.providers.chat_variants import FakeChatVariantServer

    with tempfile.TemporaryDirectory() as tmp, FakeChatVariantServer() as server:
        server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
        home = Path(tmp) / "profile"
        model = LocalChat("fake-model", server.port)
        assert server.base_url == model.url
        init(home, local_chat=model)
        config = home / "config.yaml"
        config.write_text(
            config.read_text()
            + "\ngateway:\n  unmanaged_idle_exit_seconds: 8\ntelemetry:\n"
            "  shared_metrics: {enabled: false, send: false, offer_version: 2}\n"
        )
        if runtime:
            link = home / "plugin-data/memory_lite/encoder"
            link.symlink_to(runtime.resolve(strict=True), target_is_directory=True)
            db = Store(home, encoder=LocalEncoder(runtime))
            note = "Dejé el afinador de guitarra en el bolsillo exterior de la funda."
            query = "Where did I put the guitar tuner?"
            try:
                assert db.archive_entry(text=note)
            finally:
                db.encoder.close()
        else:
            db = Store(home)
            note = "Die Karte liegt in der grünen Schublade."
            query = "Wo habe ich die Karte hingelegt?"
            key = db.put("karte", ["karte"], note)
        env = {**sandbox(binary, home), "LANGUAGE": "en"}

        def ask(resume=False):
            first = len(server.requests)
            argv = [str(binary), "chat", "--oneshot", "--query-file", "-"]
            if resume:
                argv.extend(["--resume", "latest"])
            process = subprocess.run(
                argv,
                input=query,
                env=env,
                text=True,
                capture_output=True,
                check=False,
                cwd=home.parent,
                timeout=160,
            )
            assert process.returncode == 0
            (r,) = server.requests[first:]
            assert not r["invalid"] and r["path"] == "/v1/chat/completions"
            body = r["body"]
            assert body["model"] == model.model and not body.get("tools")
            assert "input" not in body
            turns = [m["content"] for m in body["messages"] if m["role"] == "user"]
            assert len(turns) == 1 + int(resume)
            assert query in turns[-1]
            return turns[-1], json.dumps(body, ensure_ascii=False)

        try:
            last, full = ask()
            assert note in last and full.count(note) == 1
            if runtime:
                from memory_lite.commands import manage_notes

                manage_notes(db, "forget d1")
            else:
                db.forget("karte", key)
            _, full = ask(resume=True)
            assert note not in full
            assert len(server.requests) == 2
        finally:
            idle(home)
        result = {
            "requests": len(server.requests),
            "recalled": True,
            "replay_clear": True,
            "cross_language": bool(runtime),
            "tools": 0,
        }
        if replay:
            result["replay"] = compare(
                *replay, server.requests[0]["body"]["messages"], query
            )
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--hermes", type=Path, required=True)
    p.add_argument("--encoder", type=Path)
    p.add_argument(
        "--server", type=Path, help="Optional verified llama-server executable"
    )
    p.add_argument("--model", type=Path, help="Optional verified Qwen GGUF")
    args = p.parse_args()
    if bool(args.server) != bool(args.model):
        p.error("Specify both --server and --model or neither")
    replay = (
        (args.server.resolve(strict=True), args.model.resolve(strict=True))
        if args.server
        else None
    )
    print(
        json.dumps(
            verify(checkout(args.hermes), args.encoder, replay=replay),
            ensure_ascii=False,
        )
    )
