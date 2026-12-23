"""Shared Telegram scenario. Inspect the actual HTTP inputs, not model wording."""

import json

from memory_lite.routing import ASTRA, SOL

OLD = "ALPHA先编译再回归"
NEW = "BRAVO全面回归检查"
MESSAGES = [
    "设计发布架构",
    "整理发布说明",
    "解释事务",
    "润色文案",
    "评审发布架构",
    "解释进程",
    "准备发版",
    "列一下计划",
    "划分模块",
    "翻译说明",
    "准备发布",
    "下次怎么发版",
    "星舟项目的数据库是 PostgreSQL。",
    "星舟项目的别名是 Orion。",
    "记住，PostgreSQL 的备份工具是 pgBackRest。",
    "Orion 如何做备份？",
    "更正，星舟项目的数据库改为 MariaDB。",
    "Orion 的数据库是什么？",
    "青松项目的数据库是 SQLite。",
    "青松项目的数据库是什么？",
]
EXPECTED = [(1, 0), (1, 0), (0, 0), (0, 0), (0, 1), (0, 0), (0, 1)] + [(0, 0)] * 5


def estimate(requests):
    import tiktoken

    enc = tiktoken.get_encoding("o200k_base")

    def size(data):
        return len(
            enc.encode_ordinary(
                json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            )
        )

    tool_tokens = sum(size(r["tools"]) for r in requests)
    prompt_tokens = sum(
        size({k: r[k] for k in ("instructions", "input") if k in r}) for r in requests
    )
    return {
        "instructions_input_est": prompt_tokens,
        "tools_est": tool_tokens,
        "total_est": prompt_tokens + tool_tokens,
    }


def inspect(server, *, control=False, count=False):
    requests = server.main_requests()
    assert len(requests) == (12 if control else len(MESSAGES))
    assert len(requests) == len(server.requests), "Unexpected auxiliary call"
    occurrences = []
    for i, req in enumerate(requests):
        assert req["model"] == (ASTRA if i in (0, 4) else SOL)
        assert req["reasoning"]["effort"] == ("high" if i in (0, 4) else "medium")
        names = {tool.get("name") for tool in req["tools"]}
        assert "read_file" in names and "session_search" not in names
        wire = json.dumps(req["input"], ensure_ascii=False)
        if i < 12:
            occurrences.append((wire.count(OLD), wire.count(NEW)))
        if control:
            continue
        assert "Save each confirmed, durable fact" not in wire
        assert wire.count("[备忘，仅供参考]") <= 1
        last = json.dumps(req["input"][-1], ensure_ascii=False)
        assert MESSAGES[i] in last
        for row in req["input"][:-1]:
            if row.get("role") == "user":
                assert "[备忘，仅供参考]" not in str(row)
            if row.get("role") == "assistant" and isinstance(row.get("content"), list):
                assert all(
                    "annotations" in p
                    for p in row["content"]
                    if p.get("type") == "output_text"
                )
        if i == 15:
            assert all(
                word in last for word in ("星舟", "PostgreSQL", "pgBackRest", "别名")
            )
        if i == 17:
            assert "MariaDB" in last and "PostgreSQL" not in last
        if i == 19:
            assert "SQLite" in last and "MariaDB" not in last

    invalid = [i + 1 for i, _ in server.invalid_requests()]
    if not control:
        assert not invalid, invalid
        assert occurrences == EXPECTED, occurrences
    result = {
        "main_calls": len(requests),
        "aux_calls": len(server.requests) - len(requests),
        "sdk_invalid_requests": invalid,
        "first_12_old_new_copies": occurrences,
        "wrong_memory_turns": sum(
            a != b for a, b in zip(occurrences, EXPECTED, strict=True)
        ),
        "after_forget_copies": sum(sum(pair) for pair in occurrences[8:]),
    }
    if count:
        result["first_12"] = estimate(requests[:12])
    return result
