"""Command language belongs to a principal. It does not select a retrieval language."""

import os
from contextlib import contextmanager
from contextvars import ContextVar

SCHEMA = """CREATE TABLE IF NOT EXISTS command_ui(
 id INTEGER PRIMARY KEY CHECK(id=1), language TEXT NOT NULL
);
"""
_CURRENT = ContextVar("memory_lite_ui", default="zh")
KINDS = {
    "source": "原文",
    "owner": "本人",
    "other": "他人",
    "unknown": "未确认",
    "criterion": "标准",
    "fact": "事实",
    "episode": "经历",
    "choice": "选择",
    "outcome": "结果",
    "counterexample": "反例",
    "advice": "建议",
    "correction": "更正",
}
FIELDS = {
    "本人": "Owner",
    "数据库": "Database",
    "部署方式": "Deployment",
    "开发语言": "Programming language",
    "项目目标": "Project goal",
    "下一步": "Next step",
    "进度": "Progress",
    "别名": "Alias",
    "终端": "Terminal",
    "编辑器": "Editor",
    "设备": "Device",
    "写作风格": "Writing style",
    "写作示例": "Writing example",
    "决策偏好": "Decision preference",
    "发送边界": "Sending policy",
    "个人记录": "Personal note",
    "经验": "Experience",
    "回复风格": "Reply style",
    "回复语言": "Language",
    "纠错要求": "Correction preference",
    "旧库": "Legacy",
    "共享": "Shared",
    "手工": "Manual",
    "本人陈述": "Owner statement",
    "本人确认": "Owner approved",
    "V1 导入": "Imported from V1",
    "回复格式": "Reply format",
    "存储位置": "Storage",
    "备份工具": "Backup tool",
    "测试框架": "Test framework",
    "依赖": "Dependency",
    "框架": "Framework",
    "发布流程": "Release process",
    "测试要求": "Testing policy",
    "代码规范": "Code style",
    "评审要求": "Review policy",
    "文档要求": "Documentation policy",
    "恢复": "Restored",
    "待首次检索": "Not yet used",
    "正常": "Ready",
    "故障，暂用关键词和图谱": "Unavailable, using local text search",
    "触发词或关系": "Trigger or relation",
    "图谱或偏好": "Graph or preference",
}
ERRORS = {
    "无效的名称或优先级": "Invalid note name or priority.",
    "需要 1 到 8 个触发词，每个 2 到 48 个字符": "Use 1 to 8 triggers of 2 to 48 characters each.",
    "备忘必须是单行短文本，禁止保存凭据或控制字符": "Use a short, single line without credentials or control characters.",
    "版本冲突，请先用 /memo list 核对，再用 /memo replace 指定版本": "Revision conflict. Check /memo list before using /memo replace.",
    "备忘已满，请先清理过期条目": "Note capacity reached.",
    "待核对的备忘已满": "Pending note capacity reached.",
    "没有可恢复的上一版": "No prior revision is available.",
    "没有匹配的记录或版本已变更": "The record is missing or has changed.",
    "仅限本人私有档案": "Private archive access is limited to the owner.",
    "建议已失效": "This proposal has expired.",
    "判断依据已过期，请拒绝该建议": "The evidence expired. Reject this proposal.",
    "档案内容、作者或长度不合要求": "Check the author, length and characters of the source.",
    "发现疑似私密字段，未导入": "Potentially sensitive data rejected.",
    "档案已满": "Archive capacity reached.",
    "需要本人的一段原话": "Enter at least three characters from your own statement.",
    "每日上限为 1 至 100 次": "Set a daily limit from 1 to 100.",
    "没有匹配的待核对原话": "Pending quote not found.",
    "请输入正确的版本或页码。": "Enter a positive revision or page number.",
    "仅所有者可以向已配置的成员共享项目技术字段。": "Only the owner can share with a configured member.",
    "没有可共享的技术字段，请核对完整项目名。": "No shareable technical facts. Check the full project name.",
    "原文检索需要 3 至 80 个字符": "Use 3 to 80 characters for literal source search.",
}


def default_language(value=None):
    if value in ("zh", "en"):
        return value
    loc = next(
        (
            os.environ[k]
            for k in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
            if os.environ.get(k)
        ),
        "",
    )
    return "zh" if loc.lower().startswith("zh") else "en"


@contextmanager
def use(language):
    key = _CURRENT.set(language)
    try:
        yield
    finally:
        _CURRENT.reset(key)


def text(en, zh):
    return zh if _CURRENT.get() == "zh" else en


def label(code):
    english = code.capitalize() if code in KINDS else FIELDS.get(code, code)
    return text(english, KINDS.get(code, code))


def selected(db, fallback):
    """Read the principal's language from the same snapshot as note selection."""
    row = db.execute("SELECT language FROM command_ui WHERE id=1").fetchone()
    return row[0] if row and row[0] in ("en", "zh") else fallback


def language(store, change=None):
    with store.connect(write=change is not None) as db:
        if change:
            db.execute("INSERT OR REPLACE INTO command_ui VALUES(1,?)", (change,))
        return selected(db, store.language)


def limitations(state):
    lines = []
    if state.paused:
        lines.append(
            text(
                "Automatic memory paused · /memo resume",
                "已暂停自动记忆 · /memo resume",
            )
        )
    elif state.mode in ("on", "auto") and not state.review_allowed:
        lines.append(
            text(
                "Read only until 00:00 UTC. Assessment limit reached.",
                "今日复核额度已用完，至 UTC 零点只读。",
            )
        )
    if not state.learning:
        lines.append(
            text("Learning disabled · /memo auto on", "自动学习已关闭 · /memo auto on")
        )
    return "".join("\n" + line for line in lines)


def error(message):
    return text(
        ERRORS.get(message, "Invalid request or record. Check /memo help."), message
    )
