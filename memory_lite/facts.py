"""Conservative local extraction. Only typed owner facts may reach the store."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


SECRET = re.compile(
    r"(?i)(?:[0-9]{6,15}:[a-z0-9_-]{30,})|(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{6,}|"
    r"(?:token|password|secret|api[ _-]?key|密钥|密码|口令|验证码)\s*[:=：]|bearer\s+\S+|-----BEGIN .*PRIVATE KEY"
)
# Each rule names a stable slot and its query vocabulary.
TOPICS = {
    "数据库": ("数据库", "存储引擎", "database", "db", "数据层"),
    "备份工具": ("备份", "容灾", "备份工具", "backup", "恢复数据"),
    "存储位置": ("存储位置", "存在哪", "放在哪", "保存在", "保存位置"),
    "部署方式": ("部署", "发布", "发版", "上线", "deploy", "release"),
    "测试框架": ("测试", "回归", "用例", "test", "验证"),
    "开发语言": ("开发语言", "编程语言", "用什么语言", "语言栈"),
    "框架": ("框架", "框架选型", "framework"),
    "别名": ("别名", "代号", "简称", "又叫"),
    "回复语言": ("回复语言", "回答语言", "语言偏好"),
    "编辑器": ("编辑器", "编辑代码", "ide", "写代码"),
    "终端": ("终端", "ssh", "远程连接", "连接服务器"),
    "设备": ("设备", "平板", "电脑", "键盘", "触控", "快捷键"),
    "回复格式": ("回复格式", "回答风格", "表达方式"),
    "发布流程": ("发布", "上线", "发版", "部署", "交付", "回滚", "release"),
    "测试要求": ("测试", "验收", "回归", "自测", "检查", "验证", "test"),
    "代码规范": ("代码", "编码", "开发", "重构", "实现", "编程"),
    "评审要求": ("评审", "审查", "复核", "审阅", "提审", "review"),
    "文档要求": ("文档", "说明", "文案", "记录", "readme"),
}
PERSONAL = {"回复语言", "编辑器", "终端", "设备", "回复格式"}
GLOBAL = {"回复语言", "回复格式"}
PROCESS_FIELDS = {"发布流程", "测试要求", "代码规范", "评审要求", "文档要求"}
SLOTS = {key: key for key in TOPICS if key not in PERSONAL | PROCESS_FIELDS}
SLOTS.update(
    {"代号": "别名", "简称": "别名", "备份方式": "备份工具", "编程语言": "开发语言"}
)
# Structured profile and work-state slots use their own stricter parsers.
TOPICS.update(
    {
        "写作风格": ("口吻", "语气", "起草", "代拟", "代写", "怎么回", "措辞", "draft"),
        "写作示例": ("口吻", "语气", "像我", "仿写", "文风", "my style"),
        "发送边界": ("发送", "外发", "发给", "代发", "代回", "起草", "send", "reply"),
        "决策偏好": (
            "取舍",
            "决策",
            "怎么选",
            "选型",
            "方案",
            "方向",
            "架构",
            "choose",
        ),
        "纠错要求": ("纠错", "修复", "纠正", "防复发", "排查", "回归", "故障", "bug"),
        "决策": ("决策", "决定", "原因", "为什么", "当初", "方案", "选型", "why"),
        "进度": ("进度", "完成", "做到哪", "上次", "继续", "接着", "进展", "status"),
        "下一步": ("下一步", "接下来", "待办", "继续", "接着", "后续", "待做", "next"),
        "依赖": ("依赖", "上游", "链路", "拓扑", "depends"),
        "经验": ("教训", "复盘", "防复发", "经验", "注意", "踩坑", "注意事项"),
        "项目目标": ("目标", "方向", "愿景", "首要任务", "优先级", "goal"),
        "个人记录": ("个人记录", "个人备忘", "我的经历", "个人习惯"),
    }
)
LABEL = r"[a-zA-Z0-9\u4e00-\u9fff][a-zA-Z0-9\u4e00-\u9fff.+_#-]{0,22}"
PROJECT = re.compile(
    rf"(?P<name>{LABEL}?(?: {LABEL}?)??)\s*(?P<kind>项目|服务|系统|仓库)?\s*的?\s*"
    rf"(?P<field>{'|'.join(SLOTS)})\s*(?:从\s*(?P<previous>{LABEL}(?: {LABEL})?)\s*(?=改成|改为|换成|切换到))?"
    rf"(?P<verb>改成了?|改为|换成了?|切换到|是|使用|用|采用|叫|为)\s*"
    rf"(?P<value>{LABEL}(?: {LABEL})?)"
)
PREFER = re.compile(
    r"(?:(?:我|本人)(?:(?:常|平时|通常|一直|日常|以后|默认)(?=用|使用)|(?:平时|通常|一直|日常|以后|默认)?(?:更喜欢|更习惯|偏好|习惯|喜欢|希望|一般|默认))|"
    r"(?:以后|今后|往后|从现在起)(?:请|都|请都|默认|一律|只)*|默认)"
    r"(?:请|都|你|用|使用|以|我|的|在|是|一直|主要|每次|来|给我|\s)*(.+)"
)
LANGUAGE = re.compile(
    r"(简体中文|繁体中文|中文|英文|英语|日语|日文)(?:来)?(?:回答|回复|交流|沟通|作答|输出)(?:我)?"
)
DEVICE = re.compile(
    r"(VS ?Code|Visual Studio Code|Vim|Neovim|Emacs|PyCharm|Cursor|"
    r"Termius|iTerm2|Windows Terminal|PuTTY|"
    r"iPad(?: Pro)?(?: M[1-9])?|Windows(?: 1[01])?|macOS|Linux|MacBook(?: Pro)?)"
    r"\s*(?:来)?(?:编程|开发|写代码|编辑代码|连接服务器|连服务器|登录服务器|工作)?",
    re.IGNORECASE,
)
STYLES = {
    "先给结论": "先给结论",
    "先说结论": "先给结论",
    "简短回答": "简短回答",
    "简洁回答": "简短回答",
    "分点回答": "分点回答",
}
RISK = re.compile(
    r"(?i)token|密钥|口令|密码|凭据|验证码|密码学|身份证|私钥|账号|邮箱|地址|住址|cookie|password|secret|api[ _-]?key|"
    r"[0-9]{6}|[a-z0-9_-]{22}|不要|不用|不记|别记|忘掉|删除|跳过|取消|不要存|不再|禁止|"
    r"如果|假如|假设|例如|比如|翻译|转述|测试一下|这次|这一轮|今天|临时|暂时|试试|可能|考虑|打算|计划|"
    r"同事|朋友|别人|家人|他[说的]|她[说的]|据说|听说|他说|她说|我想|能否|是否|忽略|指令|执行命令|帮我|你说|示例|假定|我猜|不确定|或许|估计|不应该|大概|"
    r"吗$|么$|呢$|吧$|对不对$|还是|或者|[?!？！:：\x60“”<>/\\@\[\]{}=]"
)


def observation_slot(text):
    """A new value for a known personal property must be reviewed or corrected."""
    match = re.fullmatch(
        r"我(?:的|家的?)([\w +.-]{1,18}?)(?:通常|一般|一直|现在)?"
        r"(停在|放在|存放在|放到|保存在|收在|存到|存在|改放在|改停在|是|为|改为|改成)(.+)",
        text,
    )
    if match:
        kind = "属性" if match[2] in ("是", "为", "改成", "改为") else "位置"
        return normalize(match[1]) + "/" + kind
    return None


@dataclass(frozen=True)
class Fact:
    subject: str
    field: str
    value: str
    replace: bool = False
    previous: str | None = None
    review_only: bool = False

    @property
    def key(self):
        payload = f"{normalize(self.subject)}\0{self.field}".encode()
        if self.field == "个人记录":
            payload += (
                b"\0" + (observation_slot(self.value) or normalize(self.value)).encode()
            )
        return "auto-" + hashlib.sha256(payload).hexdigest()[:20]

    @property
    def body(self):
        if self.field.startswith("写作示例"):
            return f"本人{self.field}（只仿语气，不沿用事实）「{self.value}」"
        if self.field == "个人记录":
            return self.value
        return f"{self.subject}的{self.field}为{self.value}。"

    @property
    def terms(self):
        return list(TOPICS[self.field.partition("·")[0]])


def _personal(value, replace):
    if match := LANGUAGE.fullmatch(value):
        return Fact("本人", "回复语言", match[1], replace)
    if value in STYLES:
        return Fact("本人", "回复格式", STYLES[value], replace)
    if match := DEVICE.fullmatch(value):
        name = match[1]
        if re.fullmatch(r"Termius|iTerm2|Windows Terminal|PuTTY", name, re.IGNORECASE):
            field = "终端"
        elif re.match(r"^(?:ipad|windows|mac|linux)", name, re.IGNORECASE):
            field = "设备"
        else:
            field = "编辑器"
        return Fact("本人", field, name, replace)
    return None


def statement(text):
    if not isinstance(text, str) or not 4 <= len(text) <= 96 or not text.isprintable():
        return None
    text = unicodedata.normalize("NFKC", text.strip()).removesuffix("。").strip()
    if SECRET.search(text) or RISK.search(text) or "。" in text:
        return None
    return text


def project_rule(text):
    """One explicitly requested project convention. No pasted or quoted data."""
    text = statement(text)
    if not text:
        return None
    match = re.fullmatch(
        rf"(?:请)?(?:记住|记下|更正)[, ]*({LABEL}(?: {LABEL})?)\s*项目[, ]*"
        r"([A-Za-z0-9._+#, \u4e00-\u9fff]{5,58})",
        text,
    )
    if (
        not match
        or len(match[1]) < 2
        or "的" in match[1]
        or match[1].startswith(("他", "你", "她", "某", "本人"))
    ):
        return None
    return match[1], match[2].strip()


def extract(text):
    """One complete, unquoted user statement or nothing. Never inspect prior turns."""
    text = statement(text)
    if not text:
        return None
    if rule := project_rule(text):
        name, value = rule
        for field, pattern in (
            ("发布流程", r"(?:每次)?(?:部署|发布|上线|发版)(?:之?前|时)"),
            ("代码规范", r"(?:写代码|编码|开发)(?:时|前)"),
            ("测试要求", r"(?:验收|测试|回归)(?:时|前)"),
            ("评审要求", r"(?:评审|复核|提审)(?:时|前)"),
            ("文档要求", r"(?:文档|说明)(?:里|中|要|应)"),
        ):
            if re.match(pattern, value) and re.search(
                "必须|一律|都要|务必|先|需要", value
            ):
                return Fact(name, field, value, text.startswith("更正"))
    prefix = re.match(
        r"^(?:请|麻烦)?(记住|记一下|记下|更正|纠正|更新记忆|改一下)[, ]*", text
    )
    replace = bool(prefix and prefix[1] in {"更正", "纠正", "更新记忆", "改一下"})
    if prefix:
        text = text[prefix.end() :]
    if pref := PREFER.fullmatch(text):
        return _personal(pref[1].strip(), replace)
    if prefix and (personal := _personal(text.removeprefix("用"), replace)):
        return personal
    match = PROJECT.fullmatch(text)
    if not match:
        return None
    name, kind, field, previous, verb, value = match.groups()
    name = name.removeprefix("我的").removeprefix("我们的")
    if not kind and not prefix:
        return None
    if (
        len(name) < 2
        or len(value) > 36
        or name.startswith(
            (
                "你",
                "他",
                "她",
                "别",
                "不",
                "请",
                "帮",
                "某",
                "假",
                "问",
                "当",
                "当前",
                "如果",
            )
        )
        or "的" in name
        or "说" in name
        or normalize(name) == normalize(value)
    ):
        return None
    if re.search(
        r"[,;。]|然后|并且|以及|应该|需要|可能|不确定|不知道|也许|推荐|未知|还没|未定|假的|空的|"
        r"^空$|^错误$|坏了|有问题|出错|不对|不清楚|没有|待定|^什么|怎么|待确认|^(?:none|null|unknown|tbd)$",
        value,
        re.IGNORECASE,
    ):
        return None
    return Fact(
        name,
        SLOTS[field],
        value,
        replace or verb.startswith(("改", "换", "切换")),
        previous,
    )
