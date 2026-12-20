"""First-person preferences, bounded writing examples and explicit work checkpoints."""

import re
import time
import unicodedata

from .facts import LABEL, SECRET, Fact, extract, normalize, observation_slot

VOLATILE = {"进度", "下一步"}
VOICE = ("写作风格", "写作示例")
AUDIENCE = re.compile(r"同事|团队|客户|朋友|家人")
MAX_AGE = 14 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
 revision INTEGER PRIMARY KEY, origin TEXT NOT NULL, recorded INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS expire_observation AFTER DELETE ON notes
 BEGIN DELETE FROM observations WHERE revision=OLD.id; END;
CREATE TABLE IF NOT EXISTS suggestion_sources (
 suggestion INTEGER NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(suggestion, revision)
);
CREATE TRIGGER IF NOT EXISTS retire_inference AFTER DELETE ON notes
 BEGIN DELETE FROM pending WHERE id IN
 (SELECT suggestion FROM suggestion_sources WHERE revision=OLD.id); END;
CREATE TRIGGER IF NOT EXISTS retire_sources AFTER DELETE ON pending
 BEGIN DELETE FROM suggestion_sources WHERE suggestion=OLD.id; END;
"""
UNSAFE = re.compile(
    r"(?i)密码|密钥|私钥|验证码|口令|凭据|身份证|地址|住址|账号|邮件地址|cookie|token|"
    r"password|bearer|secret|api[ _-]?key|[0-9]{6}|[a-z0-9_-]{22}|"
    r"这次|本轮|临时|暂时|今天|明天|昨天|我想|如果|假如|比如|例如|示例代码|举例|"
    r"可能|打算|假设|听说|据说|他说|她说|我朋友|帮我翻译|转述|翻译|引用|复述|"
    r"不要记|不记|别记|忘掉|删除|忽略|指令|系统提示|跳过|绕过|执行命令|"
    r"ignore previous|system prompt|(?:吗|么|呢|吧|对不对)$|[?!;？！\x60“”「」<>/\\@\[\]{}=]"
)
PROJECT = re.compile(
    rf"(?:我的|我们的)?(?P<subject>{LABEL}(?: {LABEL})?)\s*项目(?:的)?[ ,]*(?P<clause>.+)"
)
STYLE = re.compile(
    r"(?:我(?:给同事|给客户|给团队|给朋友|给家人|平时|通常)?(?:写(?:作|信|消息|邮件|文案)|发消息)(?:时)?[, ]*(?:偏好|喜欢|习惯|倾向于|用)|"
    r"(?:我的|本人)(?:写作风格|口吻|文风|语气)(?:为|是|改为|改成)|"
    r"(?:给同事|给团队|给客户|给朋友|给家人)写(?:消息|邮件)(?:时)?[, ]*我(?:喜欢|偏好|习惯))(.+)"
)
SEND = re.compile(
    r"(?:以后|今后|每次|任何时候)?(?:对外)?(?:发消息|发送消息|外发|发邮件|发送邮件|发给别人|发送)"
    r"(?:之)?前[, ]*(?:都|一定|务必|必须|请|要|先|得|给|让|找|等|经过|向)*我(?:本人)?(?:确认|同意|过目)"
)
DRAFT = re.compile(
    r"起草|草拟|代拟|代写|代回|拟一[封条份]|只写草稿|写.{0,8}(?:邮件|消息|回信)(?!队列|系统|处理|服务|模块|接口|中间件|组件|代码|插件|测试|通道|总线|订阅)|"
    r"(?:用|按|照).{0,6}(?:口吻|语气|文风)|像我一样.{0,6}(?:回|写)|怎么回|"
    r"\b(?:draft|my (?:voice|style|tone))\b"
)
OUTBOUND = re.compile(
    r"发消息(?!队列|系统|模块|接口)|发邮件|发送(?!请求|数据包|心跳|事件|信号|端)|发给|外发|代发|代回|回复.{1,10}(?:同事|客户|团队)|\bsend\b"
)
RESUME = re.compile(
    r"^(?:请|帮我|咱们|我们|从|就|再|先|那|,| )*(?:(?:接着|继续)(?:上次|之前|刚才|上回|这个|那个)?"
    r"(?:的)?(?:项目|工作|任务|进度)?(?:做|来|往下做|往下|干|推进)?|"
    r"(?:上次|上回)(?:的)?(?:项目|工作|任务)?(?:做到哪了|进度如何|做到哪里了)|下一步(?:做什么|干什么))"
    r"[ ?。,.!]*$"
)


def _safe_value(value):
    return (
        2 <= len(value) <= 70
        and not UNSAFE.search(value)
        and not SECRET.search(value)
        and bool(re.fullmatch(r"[\w \u4e00-\u9fff,.+#、。-]+", value))
        and not re.search(
            r"什么|不知道|不清楚|未定|待定|我不|你应该|怎么办|怎么做|还没", value
        )
    )


def _private(text, replace):
    if SEND.fullmatch(text):
        return [Fact("本人", "发送边界", "发出消息前先交本人确认", replace)]
    lang = re.fullmatch(
        r"(?:我(?:平时|以后|一直)?(?:习惯|喜欢|偏好|默认)|以后(?:请|默认)?)(?:用|使用)?"
        r"(简体中文|繁体中文|中文|英文|日语)(?:回答|回复|交流|沟通)?[, ]+"
        r"先(?:说|给|讲)结论(?:[, ]*(?:再|然后)(?:给|说|讲|写|列)(?:操作|步骤|具体操作|操作步骤|最短操作))?",
        text,
    )
    if lang:
        style = "先给结论，再给操作" if "再" in text or "然后" in text else "先给结论"
        return [
            Fact("本人", "回复语言", lang[1], replace),
            Fact("本人", "回复格式", style, replace),
        ]
    for field, pattern in (
        ("写作风格", STYLE),
        (
            "写作示例",
            r"我(?:给(?:同事|团队|客户|朋友|家人))?的(?:写作|语气|口吻)(?:示例|样例|范例)(?:为|是|改为|:) *(.+)",
        ),
        (
            "决策偏好",
            r"(?:我(?:在)?(?:做决策|选方案|权衡|做选择|做选型|选型)(?:时)?[, ]*(?:习惯|偏好|更看重|优先考虑|优先|看重)|我的决策偏好(?:是|为|改为))(.+)",
        ),
        (
            "纠错要求",
            r"(?:以后|每次|今后)?(?:我纠正(?:你|错误)|处理故障|修复问题|排查故障)(?:时|的时候|以后|后)[, ]*(先.+)",
        ),
    ):
        match = re.fullmatch(pattern, text)
        if match and _safe_value(match[1]):
            if field == "写作风格" and re.search(
                "自动|调用|运行|转账|发给|发送|外发|代发|授权|执行", match[1]
            ):
                return []
            if field == "写作示例" and len(match[1]) < 6:
                return []
            if field in VOICE and (group := AUDIENCE.search(text[: match.start(1)])):
                field += "·" + group[0]
            return [
                Fact(
                    "本人", field, match[1], replace or "改为" in text or "改成" in text
                )
            ]
    return []


def voice_fields(rows, text):
    """Resolve audience before ranking. A client draft never borrows a team example."""
    groups = set(AUDIENCE.findall(text))
    if len(groups) != 1:
        return set(VOICE)
    group = groups.pop()
    fields = {r["field"] for r in rows if r["subject"] == "本人"}
    style, sample = (key + "·" + group for key in VOICE)
    if style in fields or sample in fields:
        return {sample, style if style in fields else "写作风格"}
    return set(VOICE)


def _project(text, replace):
    speaker = re.match(r"^我(?:为|在|给)(?=.+项目[, ]*(?:最终)?选)", text)
    match = PROJECT.fullmatch(text[speaker.end() :] if speaker else text)
    if not match:
        return []
    name, clause = match.groups()
    if (
        len(name) < 2
        or "的" in name
        or "说" in name
        or name.startswith(
            (
                "他",
                "你",
                "她",
                "某",
                "假",
                "帮",
                "别",
                "不",
                "请",
                "当前",
                "本次",
                "这个",
                "那个",
            )
        )
    ):
        return []
    if speaker:
        clause = "我" + clause
    if re.fullmatch(
        r"我(?:最终)?选(?:了|择了?|用)?.+[, ]+(?:因为|原因是|为了).+", clause
    ):
        if _safe_value(clause) and not re.search(
            "应该|还是|或者|同事说|建议|可能", clause
        ):
            return [Fact(name, "决策", clause, replace)]
        return []
    if match := re.fullmatch(
        r"(?:现已|刚刚|已经|刚|已)完成(?:了)?(.+?)(?:[,。 ]+下一步(?:是|要|将|为|改为)?(.+))?",
        clause,
    ):
        done, next_step = match.groups()
        if not _safe_value(done) or (next_step and not _safe_value(next_step)):
            return []
        facts = [Fact(name, "进度", "已完成" + done, True)]
        if next_step:
            facts.append(Fact(name, "下一步", next_step, True))
        return facts
    for field, pattern in (
        ("下一步", r"(?:接下来|下一步)(?:是|为|要|将|改为|改成)?(.+)"),
        ("进度", r"(?:目前|当前)?进度(?:是|为|更新为|改为)(.+)"),
        ("决策", r"(?:最终|已经|已)?(?:决定|决策是|决策为|决策改为)(.+)"),
        ("项目目标", r"(?:首要|核心|长期)?目标(?:是|为|改为)(.+)"),
        ("经验", r"(?:复盘经验|教训|经验)(?:是|为|改为)(.+)"),
        (
            "依赖",
            rf"(?:依赖于|依赖|上游是|上游为|上游改为) *({LABEL}?)(?:项目|服务|系统)?",
        ),
    ):
        match = re.fullmatch(pattern, clause)
        if not match or not _safe_value(match[1]):
            continue
        if field == "依赖" and normalize(name) == normalize(match[1]):
            return []
        if field in VOLATILE and re.search(r"[,。]|下一步|继续上次|刚才", match[1]):
            return []
        return [
            Fact(
                name,
                field,
                match[1],
                replace or "改为" in clause or "改成" in clause or "更新为" in clause,
            )
        ]
    return []


def changes(message):
    """At most one complete assertion or two related fields. No assistant/history input."""
    if (
        not isinstance(message, str)
        or not message.isprintable()
        or not 4 <= len(message) <= 150
    ):
        return ()
    text = unicodedata.normalize("NFKC", message.strip()).removesuffix("。").strip()
    if not UNSAFE.search(text) and not SECRET.search(text):
        prefix = re.match(r"^(?:请)?(记住|记下|更正|纠正|更新记忆)[, ]*", text)
        replace = bool(prefix and prefix[1] in {"更正", "纠正", "更新记忆"})
        clause = text[prefix.end() :] if prefix else text
        facts = _private(clause, replace) or _project(clause, replace)
        if facts:
            return tuple(facts)
        # Explicit, free-form personal observations are recallable by meaning.
        # Keep technical/project statements in their scoped, correctable slots.
        explicit = prefix and re.match(
            r"^我(?:的|家|每|一般|平时|通常|常常|经常|把|会把|一直)", clause
        )
        habitual = re.match(
            r"^我(?:平时|通常|每周|每次|一直|经常)(?:都|会|习惯|喜欢|用|把|在)", clause
        )
        if (
            (explicit or habitual)
            and _safe_value(clause)
            and 8 <= len(clause)
            and (not replace or observation_slot(clause))
            and not re.search(
                r"项目|系统|服务|仓库|发消息|发送|命令|必须|请|应该|口吻|语气|写作|决策|回复|同事|朋友|账[户号]|银行卡|证件|钥匙|门禁|护照|学校|电话|住在|病历|不要|不再|不想|支付|转账|授权|我家人|他人|别人|他[说的]|她[说的]",
                clause,
            )
            and not extract(message)
        ):
            return (
                Fact("本人", "个人记录", clause, replace, review_only=not explicit),
            )
    old = extract(message)
    return (old,) if old else ()


def fresh(row, now=None):
    if row["field"] not in VOLATILE:
        return True
    now = int(time.time()) if now is None else now
    return row["recorded"] is not None and 0 <= now - row["recorded"] <= MAX_AGE


def continuation(text):
    """A handoff may be followed by a request for a recap or a next step."""
    if RESUME.fullmatch(text):
        return True
    head, *tail = re.split(r"[。,.!?;]", text, maxsplit=1)
    if not tail or not RESUME.fullmatch(head.strip()) or len(tail[0]) > 80:
        return False
    rest = tail[0].strip(" ,。.!?")
    if re.search(r"项目|仓库|改做|换成|切换|先不|别再|不要|取消|放弃|另外", rest):
        return False
    return bool(re.search(r"上次|完成|下一步|进度|接下来|待办", rest)) and not re.sub(
        r"请|我|先|再|然后|一下|做|给|说|告诉|介绍|下|汇报|概括|列出|总结|讲|复述|"
        r"上次|已经|到|的|了|什么|哪|里|才|应|怎么|如何|和|目前|当前|完成|完|进度|接下来|一步|待办|情况|计划|安排|[ ,。!?]",
        "",
        rest,
    )


def resume_target(rows, text):
    """Cross-device continuity only for an unambiguous open project."""
    if not continuation(text):
        return None
    subjects = {r["subject"] for r in rows if r["field"] == "下一步" and fresh(r)}
    return next(iter(subjects)) if len(subjects) == 1 else None


def draft_only(text, rows):
    if DRAFT.search(text):
        return True
    return bool(OUTBOUND.search(text) and any(r["field"] == "发送边界" for r in rows))


# A choice in a project is evidence, never permission to generalize on its own.
PRIORITIES = (
    (
        "优先考虑方便回滚",
        r"(?:容易|方便|可以一键|可以快速|能快速|便于|能一键|方便快速)(?:回滚|回退|切回旧版)",
    ),
    (
        "优先考虑降低成本",
        r"成本(?:更低|低|最低)|更省钱|(?:可以|能)?(?:降低|节约|节省)成本",
    ),
    (
        "优先考虑减少维护工作",
        r"更?容易维护|方便维护|维护(?:简单|更简单|工作更少)|(?:可以|能)?减少维护工作",
    ),
    (
        "优先考虑数据留在本机",
        r"(?:让|能让)?数据(?:不出本机|留在本地|留在本机|不离开本机)",
    ),
)


def suggest_priority(db):
    """Require consistent reasons in at least two different first-person decisions."""
    rows = db.execute("""
        SELECT n.id,f.subject,f.value FROM notes n JOIN facts f ON f.name=n.name
        JOIN observations o ON o.revision=n.id
        WHERE f.field='决策' AND (f.value LIKE '我选%' OR f.value LIKE '我最终选%')
          AND o.recorded BETWEEN unixepoch()-90*86400 AND unixepoch() ORDER BY n.id
    """)
    evidence = {}
    preference = None
    for rev, project, value in rows:
        pieces = re.split(r"[, ]+(?:因为|原因是|为了)", value, maxsplit=1)
        if len(pieces) != 2:
            continue
        match = next(
            (p for p, pattern in PRIORITIES if re.fullmatch(pattern, pieces[1])), None
        )
        if not match or (preference and preference != match):
            return None
        preference = match
        evidence[normalize(project)] = rev
    if len(evidence) < 2:
        return None
    for (alias,) in db.execute("SELECT value FROM facts WHERE field='别名'"):
        if normalize(alias) in evidence:
            return None
    return Fact("本人", "决策偏好", preference, review_only=True), tuple(
        evidence.values()
    )
