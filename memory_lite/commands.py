"""Local management operations, reached only after principal authorization."""

import re

from . import archive_commands, i18n
from .facts import normalize
from .i18n import label as ui_label
from .i18n import text as tx
from .persona import fresh
from .sharing import local_first


def _page(lines, command, page):
    offset = (page - 1) * 6
    shown = lines[offset : offset + 6]
    if len(lines) > offset + 6:
        shown.append(f"/memo {command} {page + 1}")
    return "\n".join(shown) or tx("No records on this page.", "本页没有记录。")


def _graph(store, subject, page):
    """An explicit read of a graph is separate from the tiny model context."""
    with store.connect() as db:
        rows = store._rows(db)
        links = db.execute(
            "SELECT parent,child FROM links ORDER BY parent,child"
        ).fetchall()
    rows.extend(local_first(rows, store.published()))
    label = normalize(subject)
    entries = {
        r["subject"]
        for r in rows
        if r["field"]
        and fresh(r)
        and (
            not label
            or label == normalize(r["subject"])
            or r["field"] == "别名"
            and label == normalize(r["value"])
        )
    }
    lines = [
        (tx("Shared · ", "共享 · ") if r["id"] < 0 else "")
        + f"{ui_label(r['subject'])} → {ui_label(r['field'])} → {r['value']}"
        for r in rows
        if r["subject"] in entries and fresh(r)
    ]
    lines.extend(f"{a} → {b}" for a, b in links if not label or label in (a, b))
    return _page(sorted(lines), "graph " + subject if label else "graph", page)


def manage_notes(store, raw_args, *, recent=None, review=None):
    """Plugin command shared by the official Hermes surfaces. No model call."""
    parts = raw_args.strip().split()
    choice = (
        parts[1]
        if len(parts) == 2 and parts[0] == "lang" and parts[1] in ("zh", "en", "auto")
        else None
    )
    with i18n.use(i18n.language(store, choice)):
        if parts and parts[0] == "lang":
            return (
                tx("Command language · English", "命令语言 · 简体中文")
                + " · /memo lang en|zh|auto"
            )
        try:
            if parts == ["why"]:
                result = archive_commands.receipt(store, recent)
            else:
                result = _manage(store, raw_args, review=review)
            if review and parts in (["why"], ["status"]):
                result += review.notice(store)
            if review and (
                parts in (["pause"], ["auto", "off"])
                or len(parts) > 1
                and parts[0] == "deep"
            ):
                review.reset_if_inactive(store)
            return result
        except ValueError as exc:
            raise ValueError(i18n.error(str(exc))) from None


def _manage(store, raw_args, *, review=None):
    text = raw_args.strip()
    parts = text.split()
    if not parts or text == "help":
        return tx(
            "/memo lang en|zh|auto · /memo pause | resume\n/memo name term1,term2 text\n/memo list [page]\n"
            "/memo replace name revision terms text\n/memo forget name revision\n/memo undo name revision\n"
            "/memo find question · /memo why [question]\n/memo auto [on|off] · /memo status\n"
            "/memo profile | work | reindex | graph [subject] [page]\n"
            "/memo share project member · /memo unshare project member · /memo shared\n"
            + archive_commands.EN_HELP
            + "\n/memo pending [page] · /memo accept id · /memo reject id · /memo usage",
            "/memo lang en|zh|auto · /memo pause | resume\n/memo 名称 触发词1,触发词2 正文\n/memo list [页码]\n"
            "/memo replace 名称 原版本 触发词 正文\n/memo forget 名称 版本\n"
            "/memo undo 名称 版本\n/memo find 问题\n/memo why [问题]\n/memo auto [on|off]\n"
            "/memo status | profile | work | reindex\n/memo graph [主体] [页码]\n"
            "/memo share 项目名 成员名\n/memo unshare 项目名 成员名\n/memo shared\n"
            + archive_commands.HELP
            + "\n"
            "/memo pending [页码]\n/memo accept 编号 或 /memo reject 编号\n/memo usage",
        )
    if text == "status":
        return store.status()
    if parts[0] in ("pause", "resume"):
        if len(parts) != 1:
            return "/memo pause · /memo resume"
        store.pause(text == "pause")
        if text == "pause":
            return tx(
                "Automatic recall and learning paused. Manual commands and Hermes chat history are separate. /memo resume",
                "自动召回和学习已暂停。手动命令和 Hermes 聊天历史仍独立可用。/memo resume",
            )
        return tx("Previous memory settings restored.", "已恢复原来的记忆设置。")
    result = archive_commands.handle(store, text, parts, positive)
    if result is not None:
        return result
    if parts[0] == "graph":
        page = positive(parts.pop()) if parts[-1].isdigit() else 1
        return _graph(store, " ".join(parts[1:]), page)
    if text == "reindex":
        if not store.encoder:
            return tx(
                "Local encoder unavailable. Text and graph search still work.",
                "没有安装本地检索模型，仍可使用关键词和图谱。",
            )
        count = store.reindex(rebuild=True)
        return tx(f"Rebuilt {count} local embeddings.", f"已重建 {count} 条本地向量。")
    if parts[0] in {"profile", "work", "shared"} and len(parts) <= 2:
        page = positive(parts[1]) if len(parts) == 2 else 1
        if parts[0] == "shared":
            return _page(store.publications(), "shared", page)
        with store.connect() as db:
            rows = store._rows(db)
        lines = [
            f"{r['name']}@{r['id']} · {ui_label(r['origin'] or '旧库')} · "
            + ("" if fresh(r) else tx("Expired · ", "已过期 · "))
            + r["body"]
            for r in reversed(rows)
            if r["field"] and (r["subject"] == "本人") == (parts[0] == "profile")
        ]
        return _page(lines, parts[0], page)
    if parts[0] in {"share", "unshare"} and len(parts) >= 3:
        return store.share(
            " ".join(parts[1:-1]), parts[-1], revoke=parts[0] == "unshare"
        )
    if parts[0] == "why" and len(parts) > 1:
        return store.recall(text.split(maxsplit=1)[1], why=True) or tx(
            "No matching notes.", "没有命中备忘。"
        )
    if parts[0] == "list" and len(parts) <= 2:
        page = positive(parts[1]) if len(parts) == 2 else 1
        rows = store.notes()
        offset = (page - 1) * 6
        items = [
            f"{r['name']}@{r['id']}  {r['body']}" for r in rows[offset : offset + 6]
        ]
        if len(rows) > offset + 6:
            items.append(f"/memo list {page + 1}")
        return "\n".join(items) or tx("No notes on this page.", "本页没有备忘。")
    if parts[0] == "find" and len(parts) > 1:
        return store.recall(text.split(maxsplit=1)[1]) or tx(
            "No matching notes.", "没有命中备忘。"
        )
    if parts[0] == "auto":
        if text not in {"auto", "auto on", "auto off"}:
            return tx("Usage /memo auto [on|off]", "用法 /memo auto [on|off]")
        active = store.learning(None if len(parts) == 1 else parts[1] == "on")
        return (
            tx("Learning enabled.", "自动提取已开启。")
            if active
            else tx(
                "Learning disabled. Existing notes remain searchable.",
                "自动提取已关闭，已保存的备忘仍可召回。",
            )
        )
    if parts[0] == "pending" and len(parts) <= 2:
        page = positive(parts[1]) if len(parts) == 2 else 1
        offset = (page - 1) * 6
        rows = store.pending()
        lines = [
            f"#{r['id']}  "
            + (
                tx(
                    f"Inactive hypothesis from {r['sources']} projects · ",
                    f"从 {r['sources']} 个项目推测，未生效 · ",
                )
                if r["sources"]
                else ""
            )
            + (
                r["current"]
                or (ui_label(r["subject"]) + tx(" · ", "的") + ui_label(r["field"]))
            )
            + f" → {r['value']}"
            for r in rows[offset : offset + 6]
        ]
        if len(rows) > offset + 6:
            lines.append(f"/memo pending {page + 1}")
        if lines:
            lines.append(
                tx(
                    "/memo accept id or /memo reject id",
                    "/memo accept 编号 或 /memo reject 编号",
                )
            )
        if store.member is None:
            if review and page == 1:
                lines[:0] = review.lines(store)
            lines.extend(archive_commands.proposals(store, page))
        return "\n".join(lines) or tx(
            "No pending notes on this page.", "本页没有待核对的备忘。"
        )
    if parts[0] in {"accept", "reject"} and len(parts) == 2:
        if review and parts[1].startswith("s"):
            return review.resolve(store, parts[1], parts[0] == "accept")
        store.decide(positive(parts[1]), parts[0] == "accept")
        return (
            tx("Update accepted.", "已确认更新。")
            if parts[0] == "accept"
            else tx("Original retained.", "已保留原记录。")
        )
    if parts[0] == "undo" and len(parts) == 3:
        revision = store.undo(parts[1], positive(parts[2]))
        return tx(
            f"Restored and verified {parts[1]}@{revision}",
            f"已恢复并回读确认 {parts[1]}@{revision}",
        )
    if text == "usage":
        rows = store.report()[:12]
        return "\n".join(
            f"{r['day']} UTC {r['kind']} {r['model']}  {r['calls']} "
            + tx(
                f"calls · in {r['input']} · cached {r['cached']} · out {r['output']} · missing {r['missing']}",
                f"次  输入 {r['input']}  缓存 {r['cached']}  输出 {r['output']}  缺报 {r['missing']}",
            )
            for r in rows
        ) or tx("No usage recorded yet.", "尚无本地用量记录。")
    if parts[0] == "forget" and len(parts) == 3:
        if not parts[2].isdigit():
            return tx("Usage /memo forget name revision", "用法 /memo forget 名称 版本")
        store.forget(parts[1], positive(parts[2]))
        return tx("Removed from future recall.", "已从后续召回中删除。")
    if parts[0] == "replace":
        if len(parts) < 5:
            return tx(
                "Usage /memo replace name revision terms text",
                "用法 /memo replace 名称 原版本 触发词 正文",
            )
        _, name, version, terms, body = text.split(maxsplit=4)
        replace = positive(version)
    else:
        if len(parts) < 3 or parts[0] in (
            "list",
            "forget",
            "usage",
            "help",
            "auto",
            "find",
            "undo",
            "pending",
            "accept",
            "reject",
            "profile",
            "work",
            "why",
            "status",
            "reindex",
            "shared",
            "share",
            "unshare",
        ):
            return tx(
                "Usage /memo name term1,term2 text or /memo help",
                "用法 /memo 名称 触发词1,触发词2 正文，或 /memo help",
            )
        name, terms, body = text.split(maxsplit=2)
        replace = None
    revision = store.put(
        name, terms.replace("，", ",").split(","), body, replace=replace
    )
    return tx(f"Saved and verified {name}@{revision}", f"已回读确认 {name}@{revision}")


def positive(value):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", value):
        raise ValueError("请输入正确的版本或页码。")
    return int(value)
