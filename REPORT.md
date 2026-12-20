# Hermes Patches v2.1 验证报告

2026 年 12 月 20 日，Linux x86_64。使用 [Hermes v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 的 `a6a7059` 和 [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) 的 `364f658`，按上游锁文件安装，Python 3.14.11。

**结论**　适合单人隔离试用。官方 CLI 与 Telegram 私聊可以共用一套备忘和逐轮模型选择。主收益来自精简工具定义。旧图谱、研究、多人工作区、Web 界面及自动事实提取未恢复。真实模型权限、回答质量、长会话稳定性和账单没有验收。

## 这次检查了什么

| 检查 | 结果和边界 |
|---|---|
| 官方 CLI | 使用默认 Sol 启动，第一轮要求设计发布架构。Astra high 发起文件读取，回传文件后仍是 Astra high。两次用 `--resume latest` 恢复，整理走 Sol medium，重新评审走 Astra high。四次模型输入中各有一份备忘 |
| 交互会话 | v1.0.8 的独立测试终端直接启动 `hermes`，执行 `/memo` 后连续三轮收到 Astra、Sol、Astra 的请求。观察点是本机 Responses 服务，未依赖界面标签 |
| Telegram | 启动真正的 `hermes gateway run`。官方 Telegram 适配器通过 HTTP 轮询上游的本地 Bot API 模拟器。本人私聊写入、列表和两轮聊天通过，主请求依次为 Astra、Sol。群消息和其他用户没有得到回复或新增备忘。原始身份来自合成消息 |
| 插件冲突 | 只安装 memory_lite。没有修改上游源码和更新钩子。已有其他模型、提供方、显式非默认推理强度和其他中间件改写的模型不被覆盖。未知插件组合未验收 |
| 工具和上下文 | 真实 CLI 回传了合成文件内容。Telegram 的请求包含文件读取，排除了会话搜索。跨轮过滤仅供原模型使用的推理项，同一工具循环保留当前轮所需项。普通消息及工具结果保留 |
| 备忘和用量 | 测试了版本冲突、并发更新、写入回读失败回滚、分页、别名、同版本去重、身份限制、输入上限、主请求和辅助请求用量。SQLite 只保存显式备忘和汇总数据。Hermes 仍会自行保存会话 |
| 单元回归 | Python 3.11 和 3.14 分别通过 107 项。用量来自模拟响应，仅检验分组和加总 |

### 回放历史回复时的兼容性警告

官方的 [Responses 转换器](https://github.com/NousResearch/hermes-agent/blob/v1.0.8/agent/codex_responses_adapter.py)会在发送前重新构建助手的 `output_text`。两版在第二次恢复会话时，第四个请求均触发[上游测试服务](https://github.com/NousResearch/hermes-agent/blob/v1.0.8/tests/fakes/providers/openai_responses.py)的 SDK 校验警告，提示缺少 `annotations`。v1.0.8 的连续终端对话在第三轮也出现了同类警告。关闭插件的同工具集对照能复现。

测试保留原请求和警告编号，只在副本上补空列表以检查是否还有其他错误。其余错误仍令测试失败。运行时未改写历史回复文本。模拟服务仍会正常返回，真实服务是否接受该格式需要另测。如果出现回放错误，请在新会话复核并保留脱敏错误类型。

### 为什么这样分流

`pre_llm_call` 做一次本地判断。`llm_request` 在发出请求前按平台、会话和轮次应用选择，`post_llm_call` 清理该轮状态。最多存 128 条临时判断，不存任务正文。分流本身不调用模型。未使用原生服务端压缩检查点，以免跨模型重放无法安全转用的状态。压缩改用 Hermes 的 Sol 摘要路径。代价是长对话可能产生额外的摘要调用。

模型标签与会话默认值可能不同。汇总用量优先采用 Hermes 交给插件的响应模型。发生回退、提供方返回别名或缺失用量时，模型归属可能不精确。两个版本识别 [Astra 的 persistent 路由](https://github.com/NousResearch/hermes-agent/blob/v1.0.8/agent/reasoning_effort.py)，Sol 不支持该路由，`infinite` 未获解析。未测真实持久推理成本。

## 单轮输入量

v1.0.8，使用全新目录和同一句“发版需要什么准备？”。三组各发出一次 Sol medium 主请求。V2 组核验了一条命中的短备忘。表中为最终配置结果，括号内为调整托管设置前的一次对照。原始数字见[本地模拟测量](evidence/native-2.1.0.json)。

| 配置 | 工具数 | 指令与输入 | 工具定义 | 合计 | 调整前合计 |
|---|---:|---:|---:|---:|---:|
| 原版默认工具 | 19 | 3,094 | 7,335 | 10,429 | 10,429 |
| 仅缩减工具 | 8 | 1,982 | 2,177 | 4,159 | 4,167 |
| V2 加一条命中备忘 | 8 | 2,012 | 2,177 | 4,189 | 4,201 |

最终 V2 比默认组少 59.8%，比只缩工具组多 30 个估算 token。差值包括配置和运行时差异，不能当作每条备忘的固定成本。使用 tiktoken 0.14.0 的 o200k_base，分别统计紧凑 JSON 的 `instructions` 加 `input`、以及 `tools`。先前不同接口的[测量 A](evidence/benchmark-v1.0.8.json)和[测量 B](evidence/benchmark.json)仅供历史追溯。

**这组数据不能直接预测账单、相对 Codex 的价格、缓存命中率或多轮完成一项任务的成本。** 验收真实效果时，固定项目快照和任务，分别测默认工具、精简工具和 V2。记录成功率、人工修正次数、重试、输入、缓存、输出和耗时。用总费用除以通过验收的任务数。若工具缺失导致返工，优先恢复缺少的工具。

## 39 份旧补丁

以 [V1 末次提交](https://github.com/Cyrene963/hermes-patches/tree/9e6c10898f06ba404b80002167d0206278ffd4b0) 为基线，在两个干净的上游 Git 暂存区做正向和反向可应用性检查。39 份单项和 1 份合并包均未通过。单项中一份在第 2526 行附近格式损坏，合并包在第 2711 行附近格式损坏。该结果只反映旧文件是否能原样应用。

[清单](evidence/v1-inventory.csv)逐份标记范围。21 项未验收，8 项范围缩小，2 项示例通过，2 项局部通过，2 项行为不同，2 项已移除，2 项归档。另有 [v1.0.8 的逐项错误](evidence/v1-on-v1.0.8.csv)和[上游原生行为](evidence/native-contracts.json)。工具动态注册、提供方判断、请求头兼容和压缩边界只对给定样例负责。

## 如何复现

在 Linux 项目根目录，先用独立 Python 环境运行 `python -m pytest -q`。以下命令假定官方 Hermes 源码已检出到 `upstream`，版本与上文一致。用对应锁文件，不要指向已登录用户的运行入口。

```bash
(cd upstream && uv sync --frozen --no-dev --extra telegram --python 3.14)
bin=upstream/.venv/bin
"$bin/python" smoke.py
"$bin/python" -m regression.probe_native > observed.json
diff -u evidence/native-contracts.json observed.json
"$bin/python" telegram_smoke.py --hermes "$bin/hermes"
"$bin/python" benchmark.py --baseline --hermes "$bin/hermes"
"$bin/python" benchmark.py --exercise --hermes "$bin/hermes"
```

- 省略 `--baseline` 和 `--exercise` 可比较三组输入量。运行测量的 Python 还需 tiktoken，与运行 Hermes 的环境分开安装即可。首次载入分词器可能下载词表。请勿关闭 Python 断言。
- 旧版对照需要包含原始 V1 提交的 Git 仓库。执行 `python3 -m regression.check_legacy upstream` 只检查，不应用补丁。离线纠错回放 `python3 -m regression.replay --ledger 文件路径 --json` 只测试历史规则。
- v1.0.7 存在上游锁文件明确指定的 Pillow 依赖差异，按上游 `pm.pip_check` 过滤。v1.0.8 依赖一致性检查直接通过。仅在这两个固定版本做了验证。
