# Hermes Patches 3.0.0 验证报告

2026 年 12 月 20 日，Linux x86_64。测试使用合成身份和资料。官方 [Hermes v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 固定到 `a6a7059`，[v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) 固定到 `364f658`，Python 3.14.11，分别使用上游锁文件。

**结论**　可以试用本机向量召回、个人偏好、项目接续和指定成员共享。适用范围是自己或少量可信成员。检索命中、出站内容正确和回答像本人是三个不同的验收项目。尚未用真实 Astra、Sol 或 Telegram 账号进行长期测试，不能给出个人判断等价度、任务完成率或实际账单结论。

[运行实现](https://github.com/Cyrene963/hermes-patches/tree/076bb3e4013622ef9422bdfd4212a7835e860cdf) · [可读数据](evidence/native-3.0.0.json) · [架构与边界](ARCHITECTURE.md) · [迁移与回退](migration/README.md) · [历史报告](https://github.com/Cyrene963/hermes-patches/blob/a83973164b0304459e9c1610ca251b36a632cbb8/REPORT.md)

## 1　检索能找对什么

### 真实向量和重排

[跨语言测试](regression/probe_semantic.py)把短记录写入临时库，触发词设置为问题中不会出现的编号。每道题用真实 E5 和 BGE 量化权重检索，首条必须是目标才算命中。无答案的问题需要完全不带备忘。两组独立建库。第一组用于确定判定阈值，第二组用于补充检查。题量小且公开，结果只代表这个固定样本。

| 样本 | 记录 | 有答案题命中 | 漏召 | 返回错误项 | 无答案题留空 | 查询中位数 |
|---|---:|---:|---:|---:|---:|---:|
| 开发组 | 20 | 18/21 | 3 | 0 | 12/12 | 337 ms |
| 补充组 | 12 | 11/12 | 1 | 0 | 8/8 | 375 ms |

合计在 33 个有答案的问题里找到 29 个，20 个无答案的问题全部留空。**4 个漏召**分别涉及猫粮的口语问法、照片备份、读书摘录和上班下车站点。把阈值降到每个问题必返一条会放大误召风险。目前选择在证据不足时留空。这个样本不支持承诺其他数据也没有误召。

### 直接说话后混合检索

[日常场景](regression/probe_context.py)使用 18 句自然陈述，自动产生 19 条记录。把两个项目、技术选型、别名、个人物品、习惯和进度放在同一个库中。命中检查要求上下文包含目标内容，另检查项目混淆和写作风格越界。与上一节的首条向量命中指标分开。

- 26 问的调试组中有 17 问找到目标，7 问使用了向量线索。9 问应留空，全部留空。
- 12 问补充组中有 6 问找到目标，2 问使用了向量线索。6 问应留空，全部留空。
- 调试曾发现项目名会压过具体问题，询问团队人数却发出部署工具。现在项目名只决定可访问范围，语义复核会移去重复的主体名。另一次把「远程登录用什么客户端」关联到登机箱，后续补充终端主题。两组都参与过修正，属于回归用例。

### 满库与资源

[容量测试](regression/probe_runtime.py)使用每人上限 2,048 条记录，重建前后抽查的三条向量逐字节一致。损坏一条后，查询可重建，重建后全表与原快照一致。忘记后旧查询计划、索引和后续查找均无法再返回该条。另有并发删除、损坏模型和跨成员读取的[单元测试](tests/test_vector.py)。

| 单次样本 | 实测 |
|---|---:|
| 每条向量 | 1,536 字节 |
| 模型和分词器文件 | 约 412 MiB |
| 含独立推理环境 | 约 579 MiB 磁盘 |
| 本机工作进程驻留 / 峰值 | 734 / 911 MiB |
| 冷启动并写入 3 条 | 3888 ms |
| 首次查找，含首次启动重排器 | 1430 ms |
| 2,048 条重建 | 34145 ms |
| 满库热检索 | 881 ms |

以上是单次测量。输入长度、硬盘缓存、同机负载会影响耗时。多个 Hermes 进程各自可加载模型。模型进程按需启动，闲置约两分钟退出。真实机器内存紧张时可以停用本机检索，保留结构化记忆。

## 2　能否按本人的方式回答

[配对生成](regression/probe_behavior.py)从请求中间件取出最终用户项。其余输入相同，对每道题分别使用原始用户问题和带记忆的用户项。本机运行 [Qwen3-1.7B Q4_K_M](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/tree/d7f544eead698dbd1f15126ef60b45a1e1933222)，llama.cpp b13548，CPU、贪心解码、固定种子和每次 96 个输出 token 上限。测试生成器只监听临时 Unix 套接字，未安装到 Hermes。

| 验收条件 | 关闭记忆 | 开启记忆 |
|---|---:|---:|
| 10 道题达到预设内容条件 | 4/10 | 10/10 |
| 其中 4 道题的额外严格格式条件 | 1/4 | 3/4 |

完整结果逐题列在[测量文件](evidence/native-3.0.0.json)。条件包括修改数据库后不再说旧值、概括已完成和下一步、解释决定原因、引用回滚偏好、区分同事和客户、暂时改变风格、关闭已完成任务，以及面对未知或歧义时保留判断。评分用预定义关键词、禁用词和格式检查，只覆盖可观察的部分。

**实际失败**　带记忆的方案选择给出了乙，但没有遵守只输出一个字。客户稿写对称呼和本轮日期，却仍带有介绍语。这说明内容条件通过也可能需要本人编辑。前六题参与过开发，额外四题只补充检查。没有使用本人写作样本、真实模型 API 或盲评，不能从这些数字推算数字替身的相似度。

## 3　官方入口、多人权限与历史

[工作流](.github/workflows/verify.yml)使用两个固定的 Hermes 版本和独立 Python 环境。测试跑真实客户端或网关，将模型端和 Telegram 网络端替换为只在本机工作的模拟服务。检查实际请求体、SDK 校验、工具调用、SQLite 和收件人。第 2 节另测真实本机小模型生成。

| 项目 | 实验和观察 |
|---|---|
| 单元测试 | 在 Python 3.11.2、3.14.11 上各通过 335 项。覆盖识别、候选、失败、并发、容量、权限、授权撤销、向量损坏和迁移 |
| [起草与工具](regression/probe_twin.py) | v1.0.8 启用真实向量后有 11 次模型请求，v1.0.7 关闭模型后有 8 次。两版均观察到起草阶段没有工具。服务仍要求读取测试文件时，读取被拦截。下一轮架构任务恢复文件读取且升至 Astra。正在聊天时「继续」沿用当前历史，有多个待办时先确认、无工具 |
| [单人 Telegram](telegram_smoke.py) | 两版各 20 轮，额外 3 次跨 CLI 与私聊的交接请求。新增、重投、更正、删除和两端接续通过。启用向量时四条当前记录均有索引。两端历史分别保留 |
| [多人 Telegram](regression/probe_team.py) | 两版分别使用真实本机向量。三个模拟私聊账号，各版本共 18 次模型请求。全段出站上下文未检出其他人的私有测试标记。同名项目按人隔开，指定成员收到授权，第三人未收到。新版本不自动继承旧授权。成员只能读取共享资料，团队私聊无工具 |
| [2.1 升级](regression/probe_upgrade.py) | 用原版 2.1 写入并聊天，升级后删除再恢复。原对话仍在，旧插件插入的可识别副本不再出现在新请求中 |
| [2.2 升级](regression/probe_v22.py) | 以原版文件和合成数据建立副本。检查九张旧表、原备份、别名、冲突接受、撤回、索引和新交接任务 |
| [V1 数据](migration/README.md) | SQLite 用例验证按成员导入。另使用普通用户、临时 Unix 套接字和 PostgreSQL 15.20，分别在普通和启用行级权限的合成快照中验收导出与读取。未导入真实个人旧库 |

本机模拟 Telegram 服务在部分运行中记录了连接重置，保留这个观察。在单独增加方法日志的复测里，一次重置发生在 `sendChatAction` 的状态更新阶段，随后网关继续处理请求。其他未记录方法的重置不能逐一归因。 预期的收件人、请求数和数据断言均通过。这里没有长期运行的网络可靠性结论。

### 回放是否又把旧记录带给模型

沿用[固定对话](regression/dialogue.py)的前 12 轮，对同一条发布备忘做新增、替换和删除，以唯一文本统计附加的副本。2.1 曾在 10 次请求中携带错误的内容或份数，删除后还有 8 份旧副本。3.0 在两个已测版本中，错误轮次、删除后旧副本和 SDK 非法请求均为 0。2.2 的处理方式和边界继续保留。这个结果不能说明用户原话、助手曾引用的内容、摘要或备份会被擦除。

历史 `output_text` 缺少 `annotations` 的处理仍按[传输层探测](memory_lite/compat.py)决定。对标准传输先跑原校验，再补缺失字段。原版对照的触发条件见[2.2 验证报告](https://github.com/Cyrene963/hermes-patches/blob/a83973164b0304459e9c1610ca251b36a632cbb8/REPORT.md)。这里检查的是 Hermes 发出的数据，终端显示的滚动问题应单独复现。

## 4　Token、时延和费用

同一 12 轮私聊剧本，工具配置相同。对照组为同版插件关闭本机检索模型，仍有关键词和图谱能力。按 tiktoken 0.14.0 的 `o200k_base` 编码紧凑 JSON 中的 `instructions` 加 `input` 以及 `tools`。两个版本使用本机模拟回复，未发生额外辅助模型调用。

| Hermes | 本机语义模型 | 指令与输入 | 工具定义 | 估算合计 |
|---|---|---:|---:|---:|
| 1.0.8 | 关闭 | 34,509 | 21,828 | 56,337 |
| 1.0.8 | 开启 | 34,598 | 21,828 | 56,426 |
| 1.0.7 | 关闭 | 34,541 | 21,828 | 56,369 |
| 1.0.7 | 开启 | 34,552 | 21,828 | 56,380 |

同一组问题中，仅有少量需要额外语义判断。这里的差距很小，时间、临时路径、标识与提示长度都会使估算波动。不能据此推断任何请求都免费，或真实使用必然节省某个百分比。v1.0.8 的 11 次起草和交接实验中，附加的备忘文字分别估算为 `0、30、58、58、19、19、0、30、0、29、0` 个 token。只统计本轮额外文字，其他系统说明、工具和历史仍然存在。

对照 [2.2 实测数据](evidence/native-2.2.0.json)，当时 v1.0.8 的相同 12 轮估算为 56,238，2.1 为 62,986。之前单轮节约主要来自工具集合缩小，不宜套用到长期使用，更不能与上面的百分比相加。长会话压缩、模型真实推理、工具重试、缓存及输出收费都需要真实账号核对。没有测到 `infinite` 更省钱的依据。

## 5　V1 的价值和冲突

[逐份决策](evidence/v1-decisions-3.0.csv)覆盖 39 份单项补丁。插件承担其中 13 份的主要需求，另有 1 项适配修复、8 项由上游承担、2 项上游差异、11 项不加载、2 项移除、2 项归档。历史[静态分析](evidence/conflicts-v1.json)显示 133 个目标文件里有 42 个被多份补丁涉及，82 个还在旧安装流程的后续复制范围，两类会重叠。路径重叠本身不能证明行为冲突。

3.0 重新实现个人向量、关系和按人授权。没有启动 V1 的 Hindsight 服务和全套 PostgreSQL 图谱服务。公开命名空间、跨系统行级权限、群回复、全部历史快照、Web 仪表盘和独立研究工具仍不在本插件范围。旧文件、对照和[原版代码](https://github.com/Cyrene963/hermes-patches/tree/archive/v1)保留用于追溯。

## 6　复现

在 Linux 普通测试账户的项目根目录操作。测试需要开启 Python 断言，使用临时测试目录、合成账号和上游官方虚拟环境里的绝对路径。不要把现有个人资料目录或已登录的固定入口交给测试工具。下例用 `upstream` 表示已按工作流检出固定版本的官方源码，另备 pytest 9.2.0、uv 0.14.0。

```bash
python -m pytest -q
runtime="$HOME/.local/share/hermes-encoders/test-v3"
python3.11 prepare_encoder.py --dest "$runtime"
python3.11 -m regression.probe_semantic --encoder "$runtime" --verbose
python3.11 -m regression.probe_context --encoder "$runtime" --verbose
python3.11 -m regression.probe_runtime --encoder "$runtime"
(cd upstream && uv sync --frozen --no-dev --extra telegram --python 3.14)
bin="$PWD/upstream/.venv/bin"
"$bin/python" smoke.py
"$bin/python" -m regression.probe_team --hermes "$bin/hermes" --encoder "$runtime"
"$bin/python" -m regression.probe_twin --hermes "$bin/hermes" --encoder "$runtime"
"$bin/python" telegram_smoke.py --hermes "$bin/hermes" --handoff --encoder "$runtime"
```

省略 `--encoder` 可做无本地模型的 CLI 与网关对照。运行计数时在独立测试环境额外提供 tiktoken 0.14.0 和对应词表，给 `probe_twin` 或 `telegram_smoke.py` 加 `--estimate`。安装检索环境首次需要下载，部署后检索无需网络。单元测试无需下载权重。

历史迁移对照需要 Git 中已有对应提交。只导出已审查的安装和插件文件。

```bash
old21=$(mktemp -d)
old22=$(mktemp -d)
git archive 981339c0dcd6518e38825024d657592437d17f56 install.py profile.yaml memory_lite | tar -xf - -C "$old21"
git archive a83973164b0304459e9c1610ca251b36a632cbb8 install.py profile.yaml memory_lite | tar -xf - -C "$old22"
"$bin/python" -m regression.probe_upgrade --control-v21 "$old21" --hermes "$bin/hermes"
"$bin/python" -m regression.probe_v22 --control-v22 "$old22" --encoder "$runtime"
```

另可在普通测试账户下运行 `python3 -m regression.probe_pg /path/to/postgresql/bin`。配对生成实验使用 `python3 -m regression.probe_behavior --llama-server /path/to/llama-server --model /path/to/model.gguf --verbose`。生成器和模型要自行放在仓库之外，核对[测量文件](evidence/native-3.0.0.json)中的版本和摘要。其他官方工具、归类、回放和版本检查见[工作流](.github/workflows/verify.yml)。

后续实机验收建议选本人已知正确答案的一组问题、几项过去做过的项目决策和已发出的非敏感文稿。固定问题和模型，记录事实错误、遗漏、人工修改量、误用旧信息、工具调用、缓存和实际花费。最后按完成且验收过的任务计算成本。涉及身份或发出的内容应由本人确认。
