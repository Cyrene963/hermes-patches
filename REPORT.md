# Hermes Patches 2.2.0 验证报告

2026 年 12 月 20 日，Linux x86_64。官方 [Hermes v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 固定到 `a6a7059`，[v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) 固定到 `364f658`。两个版本各自按上游锁文件安装，Python 3.14.11。与 [2.1.0](https://github.com/Cyrene963/hermes-patches/tree/981339c0dcd6518e38825024d657592437d17f56) 对照。

**发布判断**　可进入单人隔离试用。验证对象是本地 SQLite、真实 Hermes 进程和它们发出的 HTTP 请求。模型和 Telegram 使用本机模拟服务，回答固定，账户是临时合成身份。真实模型质量、商用账号可用性、连续运行可靠性和费用仍需独立验收。

[测量汇总](evidence/native-2.2.0.json) · [设计及数据边界](ARCHITECTURE.md) · [39 份补丁逐项决策](evidence/v1-decisions-2.2.csv) · [升级与迁移](migration/README.md)

## 1　备忘为何在对话里重复

[对照剧本](regression/dialogue.py)先用指令写入一条发布备忘，进行两轮发布相关问答，再插入两轮无关问题。第 5 次请求前替换正文，第 9 次前删除，再问包含原触发词的问题。模型回复只返回测试编号。统计请求中两个唯一正文分别出现了几次，避免把模型主动转述当作插件注入。

| 连续 12 次主请求 | 2.1.0 | 2.2.0 |
|---|---:|---:|
| 与预期版本或数量不符的请求 | 10 | 0 |
| 删除后 4 次请求仍携带的插件正文副本 | 8 | 0 |
| SDK 校验失败的请求 | 10 | 0 |
| 额外模型调用 | 0 | 0 |

两版 Hermes 均得到表中结果。第 1、2 次应只命中原记录，第 5、7 次应只命中新记录，其余不应有附加正文。2.1 在第 3、4 次仍传旧版，第 5 至 12 次均同时携带两版。根因是把检索结果写到会话中的 `api_content`，后续请求照常重放。

2.2 只修改出站请求，且每次发出前复核备忘版本。旧会话升级实验另从 2.1 写入记录并聊天，升级后删除记录、用原会话继续。真实问答仍在，可识别的旧备注从新请求消失。若正文来自用户原话、模型原答、已压缩摘要或无法确认来源的旧片段，仍会保留。此处验证的是模型请求，终端滚动区显示不在本测试内。

## 2　跨入口与回放

| 场景 | 真实运行和检查内容 |
|---|---|
| 官方 CLI 和文件工具 | 首次设计发布架构时 Astra high 读取测试文件。文件回传仍是 Astra high，连续两次恢复会话分别为 Sol medium 和 Astra high。每次模型请求恰好有一份命中的备忘，工具结果保留，跨用户轮不带入前轮专用推理 |
| 交互终端 | v1.0.8 在单独的终端直接运行 `hermes`，输入本地备忘后连续三轮。观测到 Astra、Sol、Astra 三个请求，每轮一份备忘，SDK 校验通过 |
| Telegram 网关 | 启动 `hermes gateway run`，官方适配器向本机 Bot API 模拟器长轮询。20 轮准入消息发出 20 个主请求、0 个辅助请求。覆盖同一入站消息重投、陌生人与群聊拒绝。附加的 8 轮验证项目、更正、别名、一跳查找和相邻项目隔离 |
| 双向交接 | 上述 20 轮后，在网关运行时另开官方 CLI，读到本人私聊建立的项目数据库值，随后从 CLI 更正，原私聊下一问读到新值。额外 3 次主请求，分别排除了另一个入口的回复编号 |
| 缓存统计 | 测试服务分别报告 40 和 25 个已缓存输入 token。检查 Astra 的三次输入共 300、缓存 40，Sol 的一次输入 100、缓存 25，缓存未重复加到总输入 |
| 可选 Sol 归类 | 两版均通过 Hermes 插件 LLM 接口调用一次本机模拟模型。只提交约定子句，未额外带入项目名和历史。接受建议前不能召回。模拟超时、无效 JSON 结构、非预期模型、禁用和取消均不生效 |
| 维护 | 2.1 旧安装文件在运行前按固定摘要校验。新装拒绝覆盖旧目录。升级备份后比对旧数据，模拟建表失败时回滚配置、插件和数据库。针对 SQLite 和临时 PostgreSQL 15 分别测试图谱导入 |
| 单元回归 | Python 3.11 与 3.14 各通过 224 项。覆盖并发修改、别名重名、身份、版本、字符与字节限制、撤回、权限字段及不可达节点。[工作流](.github/workflows/verify.yml)另有两版 Hermes 的集成任务 |

### 历史回复缺字段

原版同工具对照的第 4 次请求仍可复现历史 `output_text` 丢失 `annotations`。对照仅在副本补空数组，用 [SDK 格式定义](https://github.com/openai/openai-python/blob/v2.54.0/src/openai/types/responses/response_output_text_param.py#L120)和[上游验证器](https://github.com/NousResearch/hermes-agent/blob/v1.0.8/tests/fakes/providers/openai_responses.py)确认错误来源。模拟服务的格式提示不代表真实服务一定拒绝。

2.2 在标准传输层运行上游预检后再处理缺失字段，原因和退出条件见[架构说明](ARCHITECTURE.md)。插件组直接检查**实际出站请求**，不允许用修过的测试副本替代。工具循环、恢复、连续私聊和交互终端中均没有出现此告警。上游仓库保持原样。其他调用模式、其他模型和第三方传输层仍须单独检查。

## 3　Token 实测

同一 12 轮私聊对照。每组使用独立全新目录、同一套输入与预设回复。两版本的工具集合保持一致。

| Hermes | 插件 | 指令与输入 | 工具定义 | 估算合计 | 与 2.1 相比 |
|---|---|---:|---:|---:|---:|
| 1.0.8 | 2.1 | 37,114 | 25,872 | 62,986 | 基线 |
| 1.0.8 | 2.2 | 34,410 | 21,828 | 56,238 | −10.7% |
| 1.0.7 | 2.1 | 37,148 | 25,872 | 63,020 | 基线 |
| 1.0.7 | 2.2 | 34,462 | 21,828 | 56,290 | −10.7% |

1.0.8 的 6,748 个估算输入差额中，4,044 来自缩短工具说明，另有 2,704 来自指令和历史输入合计的变化。后者包含停用首次画像引导、备忘处理、回放字段和运行时差异，不能全算作删除重复内容的收益。

另用 v1.0.8 官方 CLI，从空目录发送同一句「发版需要什么准备？」。每组一个 Sol medium 请求，2.2 组确认命中一条短备忘。

| 配置 | 工具数 | 指令与输入 | 工具定义 | 估算合计 |
|---|---:|---:|---:|---:|
| 原版默认 | 19 | 3,150 | 7,335 | 10,485 |
| 原版只缩工具集 | 8 | 2,034 | 2,177 | 4,211 |
| 2.2 带一条备忘 | 8 | 2,073 | 1,840 | 3,913 |

这道单轮题比默认配置少 62.7%，比只缩工具集少 7.1%。最大差异来自少载入工具。单轮与 12 轮使用不同基线，不能叠加。旧版本的[单轮数据](evidence/native-2.1.0.json)只供追溯。

测量使用 tiktoken 0.14.0 的 `o200k_base`，分别编码紧凑 JSON 中的 `instructions` 加 `input`、以及 `tools`。时间、临时路径和生成的标识会带来少量波动。未计算真实分词器封装、服务端缓存折扣、推理、输出、超长摘要、重试或价格。**无法据此推算每月费用或与 Codex 的费用差。** 可选归类按每天最多提交 3 次控制。实际请求里没有收到输出上限字段，无法保证费用硬上限。

## 4　V1 冲突与价值

只读扫描 [V1 固定提交](https://github.com/Cyrene963/hermes-patches/tree/9e6c10898f06ba404b80002167d0206278ffd4b0)。参考[静态结果](evidence/conflicts-v1.json)、[逐份决策](evidence/v1-decisions-2.2.csv)和[旧可应用性记录](evidence/v1-on-v1.0.8.csv)。

- 39 份单项补丁涉及 133 个目标文件。42 个目标有多份补丁涉及。82 个目标同时出现在旧安装流程的后续复制范围中。两类可重叠，包含测试文件。只统计可明确定位的默认复制步骤。未运行旧安装器。
- `gateway/platforms/telegram.py` 有 6 份补丁涉及，`agent/conversation_loop.py` 有 5 份。两套群聊命令对 `gateway/group_mode.py` 有 67 行相同的新增内容，两份异常处理补丁在 `agent/transports/chat_completions.py` 有 57 行相同新增内容。按同路径、去空白、非注释且至少 12 字符的不同新增行统计。相同路径或文本是审查线索，不能单独证明功能冲突。
- 旧版 39 份单项加 1 份合并包都未通过两版干净索引的完整正反向应用检查。单项有 1 份损坏，合并包也损坏。代码无法原样重放，不代表对应需求全部失效。[2.1 的旧清单](evidence/v1-inventory.csv)属于历史快照。
- 当前按 13 项单人实现、1 项适配修复、8 项交给上游、2 项记录上游差异、11 项不加载、2 项移除、2 项归档处理。按旧补丁的主要目的归类。每项写清功能边界，不能理解成等价移植了 39 份补丁。
- 保留的价值包括按人隔离、可回读写入、关系检索、纠错、撤回、工具调用前检查和会话恢复。未恢复多用户权限、共享公开区、群回复、所有历史快照、Hindsight 向量重排、完整 Web 界面和独立研究工具。V1 导入使用合成快照验证，尚未验收实际个人旧库。

## 5　复现

在 Linux 普通测试账户的项目根目录运行。单测环境安装 pytest。官方 Hermes 源码检出到 `upstream`，使用上文固定版本和对应锁文件。测试使用官方虚拟环境内的绝对入口，禁止指向已登录用户的固定工作目录。保持 Python 断言开启。

```bash
python -m pytest -q
(cd upstream && uv sync --frozen --no-dev --extra telegram --python 3.14)
bin="$PWD/upstream/.venv/bin"
"$bin/python" smoke.py
"$bin/python" -m regression.probe_native > observed.json
diff -u evidence/native-contracts.json observed.json
"$bin/python" -m regression.probe_review --hermes "$bin/hermes"
"$bin/python" telegram_smoke.py --hermes "$bin/hermes" --handoff
"$bin/python" benchmark.py --baseline --hermes "$bin/hermes"
"$bin/python" benchmark.py --exercise --hermes "$bin/hermes"
```

历史对照需本地 Git 包含旧提交。只导出已经审查的 2.1 运行文件。下面计数命令需要在测量 Python 环境中另备 tiktoken 0.14.0 及其词表，首次载入可能联网下载。GitHub 基本集成检查不需要分词器。

```bash
old=$(mktemp -d)
git archive 981339c0dcd6518e38825024d657592437d17f56 install.py profile.yaml memory_lite | tar -x -C "$old"
"$bin/python" -m regression.probe_upgrade --hermes "$bin/hermes" --control-v21 "$old"
"$bin/python" telegram_smoke.py --hermes "$bin/hermes" --estimate --control-v21 "$old"
"$bin/python" telegram_smoke.py --hermes "$bin/hermes" --estimate --handoff
"$bin/python" benchmark.py --hermes "$bin/hermes"
python3 -m regression.lookup
python3 -m regression.audit_v1 > observed-conflicts.json
diff -u evidence/conflicts-v1.json observed-conflicts.json
python3 -m regression.check_legacy upstream
```

本机有 PostgreSQL 工具时，可另执行 `python3 -m regression.probe_pg /path/to/postgresql/bin`。测试以普通用户初始化临时数据库，关闭 TCP，使用专用 Unix 套接字和只有读取权限的测试角色，结束后停库。迁移细节见[维护说明](migration/README.md)。

## 6　真实使用的下一道验收

选取相同项目快照上的修复、重构、长会话恢复、纠正旧事实和换入口继续任务。对照原版、缩工具、2.2 三组，使用相同模型权限和明确的验收条件。每项分别记录通过与否、人工纠正、额外工具、重试、实际缓存、输入、输出、总耗时和账单。以总费用除以通过验收的任务数。若少载工具增加返工，优先恢复缺失能力。当前证据不足以建议直接替换所有用户的主分支。
