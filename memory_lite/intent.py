"""Bounded local reading of the current turn, shared by recall and tool limits."""

import re
from dataclasses import dataclass

# A message queue or mail client is not an addressed message.
_TECH = r"(?!队列|系统|处理|服务|模块|接口|中间件|组件|代码|插件|测试|通道|总线|订阅|客户端|的?(?:函数|回调|方法|脚本|接口|代码|程序))"
_RECIPIENT = (
    r"(?:这位|那位|我的|那边的)?(?:同事|团队|客户|朋友|家人|对方|他|她|他们|她们)"
)
_REPLY = r"(?<![返找收取拿撤驳跳调传寄带读])(?:回复|回覆|回)(?:一下|下|个|句话|一句话?|几句|一条|一封)?"
_DRAFT = re.compile(
    r"起草|草拟|代拟|代写|代回|拟一[封条份]|拟(?:个|一个)(?:回复|回信|邮件|消息|答复|草稿)|只写草稿|"
    rf"写.{{0,8}}(?:邮件|消息|回信){_TECH}|"
    r"(?:用|按|照).{0,6}(?:口吻|语气|文风|口气)|像我一样.{0,6}(?:回|写)|怎么回|"
    rf"{_REPLY}(?:给)?{_RECIPIENT}(?!端|的(?:请求|事件|回调))|"
    rf"(?:给|替|帮){_RECIPIENT}{_REPLY}(?!滚|退|调|收|传|归|家|去|来|款|访)|"
    rf"{_REPLY}(?:邮件|消息|微信|短信|私信|回信){_TECH}|"
    r"(?:帮我|替我|麻烦你|请你)(?:写个|写一条|想个|拟个)?回复(?:一下|下|几句|一句|一条|一封|[,。 ]|$)|"
    r"\b(?:draft|my (?:voice|style|tone)|reply to (?:my |the )?(?:client|colleague|customer|team))\b"
)
_OUTBOUND = re.compile(
    rf"发(?:送)?(?:消息|邮件){_TECH}|发送(?!请求|数据包|心跳|事件|信号|端|消息|邮件)|"
    r"发给|外发|代发|代回|回复.{1,10}(?:同事|客户(?!端)|团队)|\bsend\b"
)
_CHOICE = re.compile(
    r"(?:选|挑)(?:哪(?:一?[个款种项版套]|边)|什么(?:好|合适|比较|更))|"
    r"(?:建议|推荐|更倾向于|更看好)(?:我)?(?:用|选|挑)?哪(?:一?[个款种项版套]|边)|"
    r"\bwhich (?:one|option|version) (?:would|should)\b"
)
_CRITERIA = re.compile(
    r"(?:这次|本次|临时|本轮|这回).{0,18}(?:优先|先看|只看|只考虑|仅考虑|只在乎|先考虑|"
    r"按(?!我(?:的)?(?:偏好|习惯|标准)).{0,6}(?:选|比较|决定)|更看重|最看重|以.{1,12}为准|放在第一)|"
    r"(?:忽略|不要|不用|别按|不按|抛开).{0,8}(?:决策偏好|我的偏好|以往的标准|平时的习惯)"
)
_VOICE_OVERRIDE = re.compile(
    r"(?:不用|不要|别用|别按|不按|忽略|换个|换种|改用).{0,16}(?:口吻|文风|语气|口气|风格)|"
    r"(?:这次|本轮|临时|本次|这回).{0,16}(?:正式|简洁|短句|活泼|随意|严肃|客气|委婉|幽默|轻松|换一种)"
)
_REPLY_OVERRIDE = re.compile(
    r"(?:本轮|这次|临时|本次|这回).{0,8}(?:回复|回答|用|写|说)"
)
_PREVIOUS = re.compile(r"上次|上回|之前")
PRIVATE_TURN = re.compile(
    r"(?:不要|不用|别|不准|不许|禁止|无需|不必|不要再|这次不|暂时不)(?:再|去|给我|自动)?"
    r"(?:查档|记录|记住|保存|存档|记下|存入|学习我|(?:查|读|用|加载|翻|参考|调用|搜索|检索).{0,9}(?:记忆|回忆|历史|记录|档案|备忘|资料))|"
    r"无痕(?:模式|对话)|隐私模式|\b(?:without memory|off the record|(?:do not|don't|never) (?:remember|store|save|use memory))\b"
)
_RESUME = re.compile(
    r"^(?:请|帮我|咱们|我们|从|就|再|先|那|,| ){0,8}(?:"
    r"(?:接着|继续)(?:上次|之前|刚才|上回)?(?:的|说的)?(?:这个|那个)?"
    r"(?:项目|工作|任务|进度|活儿?)?(?:做|来|往下做|往下|干|推进)?|"
    r"(?:上次|上回|之前)(?:的|说的)?(?:那个)?(?:项目|工作|任务)?"
    r"(?:做到哪(?:儿|里)?了|进度如何|到哪一步了|进行到哪(?:儿|里)?了)|"
    r"(?:上次|上回|之前)(?:的|说的)?(?:那个|那件)?(?:项目|工作|任务|事)[, ]*(?:我们|咱们)?(?:接着|继续)(?:做|干|推进)?|"
    r"下一步(?:做什么|干什么))"
    r"(?:一下)?(?:吧|呢|啊|呀)?[ ?。,.!]*$"
)


def _continuation(text):
    """A handoff may be followed by a request for a recap or a next step."""
    if _RESUME.fullmatch(text):
        return True
    head, *tail = re.split(r"[。,.!?;]", text, maxsplit=1)
    if not tail or not _RESUME.fullmatch(head.strip()) or len(tail[0]) > 80:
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


@dataclass(frozen=True)
class Intent:
    compose: bool
    outbound: bool
    choice: bool
    override_choice: bool
    override_voice: bool
    override_reply: bool
    continuing: bool
    previous: bool

    def draft_only(self, rows):
        return self.compose or (
            self.outbound and any(row["field"] == "发送边界" for row in rows)
        )


def classify(text):
    """Receive normalized, bounded text. Do not retain the question itself."""
    return Intent(
        compose=bool(_DRAFT.search(text)),
        outbound=bool(_OUTBOUND.search(text)),
        choice=bool(_CHOICE.search(text)),
        override_choice=bool(_CRITERIA.search(text)),
        override_voice=bool(_VOICE_OVERRIDE.search(text)),
        override_reply=bool(_REPLY_OVERRIDE.search(text)),
        continuing=_continuation(text),
        previous=bool(_PREVIOUS.search(text)),
    )
