"""Owner-only management through the official /memo command. No auxiliary calls."""

import json
import re

from . import archive, decisions, i18n, library, signals
from .i18n import label as ui_label
from .i18n import text as tx

EN_HELP = (
    "/memo deep [off|read|suggest|on|auto] [daily limit]\n"
    "/memo save text · /memo archive [page] · /memo cases [page]\n/memo cases help · record a choice and its outcome\n"
    "/memo search [other|unknown] query · /memo grep phrase\n"
    "/memo source dID [page|manual|restore] · /memo forget dID or aID\n"
    "/memo accept pID or /memo reject pID"
)
NAMES = {"deep", "archive", "save", "source", "cases", "grep", "search"}
HELP = (
    "/memo deep [off|read|suggest|on|auto] [每日上限]\n"
    "/memo save 原话 · /memo archive [页码] · /memo cases [页码]\n/memo cases help · 记录选择、结果和反例\n"
    "/memo search [other|unknown] 问题 · /memo grep 原文\n"
    "/memo source d编号 [页码|manual|restore] · /memo forget d编号 或 a编号\n"
    "/memo accept p编号 或 /memo reject p编号"
)


def receipt(store, recent):
    """Owner-only local inspection. Never re-run a search or quote the answer."""
    missing = tx(
        "No current receipt in this session. Preview a question with /memo why question.",
        "当前会话没有可核对的上轮记录。可用 /memo why 问题 预览。",
    )
    if store.member is not None or recent is None or recent.generation < 0:
        return missing
    with store.connect() as db:
        db.execute("BEGIN")
        state = decisions.controls(db)
        if state.paused or state.generation != recent.generation:
            return missing
        if not recent.ids:
            return tx(
                "No archive quotes added last turn. Notes, prior chat and auxiliary calls are separate.",
                "插件上一轮没有附加档案原话。小备忘、会话历史和辅助调用另计。",
            )
        rows = library.read(db, recent.ids)
        if any(k not in rows or rows[k]["manual"] for k in recent.ids):
            return missing
    ids = ", ".join(f"d{k}" for k in recent.ids)
    return (
        tx(
            f"Last turn · archive quotes added to the main request · {ids} · {recent.size} bytes\n"
            "This does not verify the answer. Check the original with",
            f"上轮主请求附加的档案原话 · {ids} · {recent.size} 字节\n"
            "这不能证明回答正确。查看原文用",
        )
        + f" /memo source d{recent.ids[0]}"
    )


def configuration(store, args, positive):
    if (
        len(args) > 2
        or (args and args[0] not in {"off", "read", "suggest", "on", "auto"})
        or (args[:1] == ["suggest"] and len(args) > 1)
    ):
        return tx(EN_HELP, HELP)
    if args and args[0] == "suggest" and not signals.can_suggest(store.encoder):
        return tx(
            "Local suggestions require the multilingual encoder.",
            "会话候选需要本机多语言语义模型。",
        )
    if args and args[0] in {"on", "auto"} and store.assessor is None:
        return tx(
            "No review model in this profile. Manual saving and search remain available.",
            "当前配置没有接入复核模型，档案仍可手动保存和检索。",
        )
    if args and args[0] != "off" and store.encoder is None:
        return tx(
            "Install the local encoder for deep memory. Manual saving and search remain available.",
            "深度记忆需要本地语义模型。仍可手动保存和查档。",
        )
    with store.connect(write=bool(args)) as db:
        state = decisions.controls(db)
        mode, cap = state.mode, state.cap
        if args:
            mode = args[0]
            if len(args) > 1:
                cap = positive(args[1])
                if cap > 100:
                    raise ValueError("每日上限为 1 至 100 次")
            db.execute("UPDATE depth SET mode=?,daily=? WHERE id=1", (mode, cap))
            archive.invalidate(db)
            state = decisions.controls(db)
        used = state.used
    if mode == "suggest":
        return tx(
            "Deep memory suggest · no extra model requests. Matched quotes can reach the main model.\n"
            "Replaces automatic field extraction. /memo pending shows one unsaved quote per session for up to 30 min. "
            "Confirm to save. Hermes chat history is separate. /memo auto off stops learning.",
            "深度记忆 suggest · 不额外请求模型。已保存的相关摘录可发给主模型。\n"
            "取代自动字段提取。/memo pending 可查看本会话最近一条候选，最多保留 30 分钟，确认后才入库。"
            "Hermes 自身聊天记录另计。/memo auto off 可停止学习。",
        ) + i18n.limitations(state)
    if store.assessor is None:
        return tx(
            f"Deep memory {mode} · no review model\n"
            "off allows manual search. read can send relevant quotes to the main model with a local encoder. "
            "suggest also offers local session review on multilingual installations.",
            f"深度记忆 {mode} · 未配置复核模型\n"
            "off 仅允许手动查档。read 接入本机检索后可把相关摘录发给主模型。suggest 在多语言版还会提出本地会话候选。",
        ) + i18n.limitations(state)
    return tx(
        f"Deep memory {mode} · {used}/{cap} attempts today (UTC)\n"
        "off runs manual search only. read sends strong matches to the main model. "
        "suggest offers local session review. on asks Sol to select quotes and suggest new records. auto also stores complete quotes. Corrections need approval.\n"
        "on and auto replace automatic field extraction and may send this message and short excerpts to Sol for an additional request. "
        "/memo auto off stops new learning.",
        f"深度记忆 {mode} · 今日尝试 {used}/{cap} UTC\n"
        "off 只手工查档。read 强匹配时只由主模型核对。suggest 还会提出本地会话候选。on 查证并提出候选。auto 还可直接记入本人原话，更正须确认。\n"
        "on 和 auto 取代本人库的自动字段提取，可能将本轮和少量摘录发给 Sol，产生额外用量。/memo auto off 可停止学习。",
    ) + i18n.limitations(state)


def proposals(store, page):
    with store.connect() as db:
        records = db.execute(
            "SELECT id,candidate FROM proposals ORDER BY id DESC LIMIT 7 OFFSET ?",
            ((page - 1) * 6,),
        ).fetchall()
    lines = []
    for key, payload in records[:6]:
        s = decisions.Statement(*json.loads(payload))
        parent = f" → d{s.parent}" if s.parent else ""
        lines.append(f"p{key} · {s.effective} · {ui_label(s.kind)}{parent} · {s.quote}")
    if lines:
        if len(records) > 6:
            lines.append(f"/memo pending {page + 1}")
        lines.append(
            tx(
                "/memo accept pID or /memo reject pID",
                "/memo accept p编号 或 /memo reject p编号",
            )
        )
    return lines


def _role(r):
    return (
        ui_label(r["kind"])
        + (f" → d{r['parent']}" if r["parent"] else "")
        + (
            tx(f" · Revises d{r['revises']}", f" · 更正 d{r['revises']}")
            if r["revises"]
            else ""
        )
        + (tx(" · Superseded", " · 已失效") if not decisions.available(r) else "")
        + (tx(" · Manual only", " · 仅手动") if r["manual"] else "")
    )


def _references(db, key):
    """Follow owner links by ID. Keep neighbouring quotes out of the requested page."""
    row = library.read(db, [key]).get(key)
    if not row or (
        row["kind"] == "source"
        and not row["ended"]
        and not row["revises"]
        and not row["manual"]
    ):
        return ""
    parts = [_role(row)]
    if row["created"] != row["dated"]:
        parts.append(tx(f"Recorded {row['created']}", f"收录于 {row['created']}"))
    if row["ended"]:
        replacement = db.execute(
            """SELECT v.revision FROM decision_revisions v
               JOIN documents d ON d.id=v.revision
               WHERE v.prior=? AND d.speaker='owner'""",
            (key,),
        ).fetchone()
        if replacement:
            parts.append(
                tx(f"Replaced by d{replacement[0]}", f"已由 d{replacement[0]} 更正")
            )
    if row["kind"] in {"choice", "criterion"} and decisions.available(row):
        children = db.execute(
            """SELECT x.kind,x.id FROM decisions x JOIN documents d ON d.id=x.id
               WHERE x.parent=? AND x.ended IS NULL AND d.speaker='owner'
               ORDER BY x.id DESC LIMIT 5""",
            (key,),
        ).fetchall()
        parts.extend(f"{ui_label(kind)} d{child}" for kind, child in children[:4])
        if len(children) > 4:
            parts.append("… /memo cases")
    return " · ".join(parts) + "\n"


def _source(db, key, page):
    row = db.execute(
        """SELECT d.*,c.name FROM documents d JOIN collections c ON d.collection=c.id
                      WHERE d.id=?""",
        (key,),
    ).fetchone()
    if not row:
        return tx("No matching record.", "未找到记录。")
    raw = row["original"]
    n = (len(raw) + 899) // 900
    if page > n:
        return tx("No records on this page.", "本页没有记录。")
    return (
        f"d{key} · a{row['collection']} · {row['name']}/{row['locator']} · "
        f"{ui_label(row['speaker'])} · {row['dated'] or tx('undated', '日期未知')} · {page}/{n}\n"
        + (_references(db, key) if row["speaker"] == "owner" else "")
        + raw[900 * (page - 1) : 900 * page]
        + (f"\n/memo source d{key} {page + 1}" if page < n else "")
    )


def _list(db, name, page):
    if name == "archive":
        rows = db.execute(
            """SELECT c.id,c.name,c.created,count(d.id) AS n
               FROM collections c LEFT JOIN documents d ON d.collection=c.id
               GROUP BY c.id ORDER BY c.id DESC LIMIT 7 OFFSET ?""",
            ((page - 1) * 6,),
        ).fetchall()
        lines = [
            f"a{r['id']} · {r['name']} · {r['created']} · {r['n']} "
            + tx("records", "条")
            for r in rows[:6]
        ]
    else:
        rows = db.execute(
            library.DETAIL
            + " WHERE x.kind IS NOT NULL ORDER BY d.id DESC LIMIT 7 OFFSET ?",
            ((page - 1) * 6,),
        ).fetchall()
        lines = [
            f"d{r['id']} · {r['dated']} · {_role(r)} · {r['excerpt']}" for r in rows[:6]
        ]
    if len(rows) > 6:
        lines.append(f"/memo {name} {page + 1}")
    return "\n".join(lines) or tx("No records on this page.", "本页没有记录。")


def _cases_help():
    return tx(
        "/memo cases choice|criterion|advice|episode|fact text\n"
        "/memo cases outcome dID text · link a result to a choice\n"
        "/memo cases counterexample dID text · link an exception to a choice or criterion\n"
        "/memo cases correction dID text · review before replacing a record\n"
        "Use the actual source ID. One quotation, recorded today (UTC).",
        "/memo cases choice 选择原话 · criterion 判断标准 · advice 给他人的建议\n"
        "/memo cases episode 经历 · fact 事实\n"
        "/memo cases outcome d编号 这次选择的结果\n"
        "/memo cases counterexample d编号 选择或标准的反例\n"
        "/memo cases correction d编号 更正原话，核对后生效\n"
        "一次一条，以 UTC 今天为准。编号见 /memo cases 或 /memo source。",
    )


def _case(store, text, parts, positive):
    # Only an explicit command supplies a role. Do not classify the words
    # or infer a parent from the last conversation or the nearest record.
    kind = parts[1]
    if kind not in decisions.KINDS or len(parts) < 3 or not archive.displayable(text):
        return _cases_help()
    linked = kind in decisions.PARENTS or kind == "correction"
    parent = None
    if linked:
        if len(parts) < 4 or not parts[2].startswith("d"):
            return _cases_help()
        parent = positive(parts[2][1:])
    elif re.fullmatch(r"[adp][0-9]+", parts[2]):
        return _cases_help()
    quote = text.split(maxsplit=3 if linked else 2)[-1]
    entry = decisions.Statement(kind, quote, decisions.today(), parent)
    saved = store.archive_entry(case=entry)
    if not saved:
        return tx(
            "Case not saved. Check for duplicates, withdrawals, an inactive or incompatible parent, or a full review queue.",
            "未保存。请检查是否重复、曾撤回、关联类型或状态不符，或待核对队列已满。",
        )
    if isinstance(saved, str):
        return (
            tx(
                f"Correction for d{parent} pending. Check /memo source d{parent} and /memo pending.\n",
                f"d{parent} 的更正尚未生效。先用 /memo source d{parent} 和 /memo pending 核对。\n",
            )
            + f"/memo accept {saved} · /memo reject {saved}"
        )
    label = ui_label(kind)
    link = f" → d{parent}" if parent else ""
    return (
        tx(f"{label} saved as d{saved}{link}.", f"{label}已存为 d{saved}{link}。")
        + f" /memo source d{saved}"
    )


def handle(store, text, parts, positive):
    name = parts[0]
    reference = len(parts) == 2 and re.fullmatch(r"[adp][0-9]+", parts[1])
    if name not in NAMES and not (name in ("forget", "accept", "reject") and reference):
        return None
    if store.member is not None:
        return tx("This archive is private to the owner.", "仅限本人私有档案。")
    if name == "deep":
        return configuration(store, parts[1:], positive)
    if name == "save" and len(parts) > 1:
        key = store.archive_entry(text=text.split(maxsplit=1)[1])
        return (
            tx(f"Quote saved as d{key}.", f"原话已存为 d{key}。")
            if key
            else tx(
                "Duplicate or previously withdrawn source.",
                "相同内容已存在或曾被撤回。",
            )
        )
    if name == "cases" and (
        len(parts) > 2 or len(parts) == 2 and not parts[1].isdigit()
    ):
        return _case(store, text, parts, positive)
    if name in ("archive", "cases") and len(parts) <= 2:
        page = positive(parts[1]) if len(parts) == 2 else 1
        with store.connect() as db:
            return _list(db, name, page)
    if name in ("accept", "reject") and parts[1].startswith("p"):
        key = store.archive_entry(
            proposal=positive(parts[1][1:]), accept=name == "accept"
        )
        if name == "reject":
            return tx("Proposal rejected.", "已丢弃候选。")
        return (
            tx(f"Accepted d{key}.", f"已确认并保存 d{key}。")
            if key
            else tx(
                "Skipped a changed, duplicated or withdrawn source.",
                "来源已变更、重复或已撤回，未写入。",
            )
        )
    if name == "forget" and parts[1][0] in ("d", "a"):
        with store.connect(write=True) as db:
            return archive.withdraw(db, parts[1][0], positive(parts[1][1:]))
    if name == "source" and len(parts) in (2, 3) and parts[1].startswith("d"):
        key = positive(parts[1][1:])
        if len(parts) == 3 and parts[2] in ("manual", "restore"):
            with store.connect(write=True) as db:
                return archive.manual_only(db, key, parts[2] == "manual")
        page = positive(parts[2]) if len(parts) == 3 else 1
        with store.connect() as db:
            db.execute("BEGIN")
            return _source(db, key, page)
    if name in ("search", "grep") and len(parts) > 1:
        other = len(parts) > 2 and parts[1] in ("other", "unknown", "owner")
        role = parts[1] if other else "owner"
        query = text.split(maxsplit=2 if other else 1)[-1]
        if name == "grep":
            with store.connect() as db:
                result = library.grep(db, query, role)
        else:
            result = library.preview(store, query, why=True, role=role)
        return result or tx("No matching record.", "未找到记录。")
    return tx(EN_HELP, HELP)
