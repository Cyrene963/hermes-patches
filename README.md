# Hermes Patches v2 · 单人试用版

从 [9e6c108](https://github.com/Cyrene963/hermes-patches/tree/9e6c10898f06ba404b80002167d0206278ffd4b0) 分出的重构分支。基线是 [Hermes v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7)。面向单个用户的本地 CLI，适合在服务器上创建独立目录试用。原部署和历史数据继续保留。

## 从哪开始

先运行只做本地判断的命令。Python 3.11 以上即可。

```bash
python3 lite.py plan "重新设计长期记忆架构"
python3 lite.py plan "总结这份架构设计文档"
```

准备好官方 Hermes CLI 后，创建专用目录。初始化不修改上游文件、全局依赖、原有配置、定时器或系统服务。若目录已存在，初始化会拒绝覆盖。运行 Hermes 本身会启动它的标准会话服务。

```bash
python3 lite.py init
python3 lite.py check
HERMES_HOME="$HOME/.hermes-lite" hermes plugins list
```

确认 memory_lite 已启用。check 只检查插件副本与模板，账号、网络、模型权限需要另行核实。专用目录不会复制原来的密钥。若目录内尚未登录，可通过 Hermes 官方登录流程配置 Codex。

```bash
HERMES_HOME="$HOME/.hermes-lite" hermes auth add openai-codex --type oauth
python3 lite.py run "总结仓库有哪些测试"
python3 lite.py run "设计跨模块的记忆架构"
python3 lite.py chat --mode astra
```

### 模型怎么选

| 入口 | 行为 |
|---|---|
| run | 读取任务开头，按本地中英文规则选择 Sol medium 或 Astra high，执行一次。可从 stdin 读入整段任务 |
| run --mode sol | 强制日常模型 |
| run --mode astra | 强制架构模型 |
| run --mode persistent | 请求 Astra 的持久推理。依赖账号及路由支持，由上游处理，仍受工具轮数等限制 |
| chat | 默认 Sol，进入交互会话。需要切换时用 Hermes 的 /model 或另起会话 |
| run --full 或 chat --full | 请求 hermes-cli 工具集，适用于需要额外能力的任务。最终工具由 Hermes、配置及凭据决定 |

规则只读前 480 个字符中的首段，跳过代码围栏后的内容。翻译和整理等场景优先用 Sol。规则可能误判，尤其是多目标指令。plan 可先查看结果。日常交互没有逐轮自动选择模型，直接使用官方入口也不会运行 route.py。路由只选择主模型，不会自行启动第二个模型。

默认选择 openai-codex 提供方，使用 Hermes 自身的工具循环。标题生成和自动后台复盘关闭。压缩、视觉、网页提取和委派指定 Sol。委派工具未默认加载。其他辅助调用和失败回退仍由上游管理，无法承诺每次都走 Sol。默认每轮最多 24 次工具迭代，长任务有可能提前结束。没有自动扣费上限。

## 记忆怎么用

只存你明确确认的短备忘。可在专用本地会话中使用下列命令。

```text
/memo release 发版,发布 发布前跑完整回归测试并检查结果。
```

也可以从命令行写入、查看、替换和删除。替换和删除要用 list 显示的当前 id。示例中的 1 和 2 假定目录刚创建且只执行本段命令。

```bash
printf '%s\n' '发布前跑完整回归测试。' | python3 lite.py put release 发版 发布 --priority 2
python3 lite.py list
printf '%s\n' '发版前先跑回归，再做干净环境安装验证。' | python3 lite.py put release 发版 发布 --replace 1
python3 lite.py forget release 2
python3 lite.py usage
```

- 每条记录一个名称、1 至 8 个触发词和一行正文。优先级 0 至 2。按明确的词语匹配召回，不做向量推断。每个专用目录最多 512 条。
- 每次最多带入 3 条，含标题和标记共 640 个 UTF-8 字节。查询取前 8192 字符。最近 16 条历史里出现过的相同版本跳过。无关问题不注入。多模态列表暂不匹配。
- SQLite 事务内回读并核对，失败回滚。相同内容幂等，修改须提供旧版本。删除只影响未来检索，历史会话、缓存与备份可能保留原文。
- 私有记录使用本地明文 SQLite。请勿保存凭据。触发时正文会发给当前模型。只支持单用户、独立系统账户和独立 Hermes 目录。不要把该目录开放为群聊或多人共享服务。不同用户应分别建立配置与数据目录。
- 关闭了内置 MEMORY.md 与 USER.md 路径以避免重复记忆，不会自动吸收聊天内容。旧图谱、语义召回、跨渠道身份和 WebUI 均未迁入。
- 工具前检查只覆盖 Hermes terminal 中的若干直接命令。常见强推会被拦截，硬重置和递归强制删除会提示确认。复合命令、其他工具和独立 Codex 运行时不保证覆盖，仍需保留主机权限控制。
- usage 按 UTC 日期累计主请求与辅助请求，不存消息、账号或会话 ID。input 含缓存，cached 是其中的命中量。missing 表示缺少用量，失败请求、流式返回和特定运行时可能缺报。用 Hermes 的 /usage、/context all 和提供方账单交叉核对。

## 怎么退出试用

退出该会话后，使用原来的 Hermes 命令和原来的目录即可。若要停用本插件，可在该专用目录执行 Hermes 的插件禁用命令并重启对应会话服务。保留独立目录以便备份。无需重置 Git，也无需对旧数据做批量迁移。

## 验证

- 运行 python3 -m pytest -q 做离线回归。测试依赖 pytest。
- 在可导入 Hermes v1.0.7 的 Python 环境中运行 python3 smoke.py。使用临时目录检查配置、插件、模型路由能力、备忘、工具检查和辅助用量。
- 在提供 hermes 命令和 tiktoken 的 Linux 环境运行 python3 benchmark.py。使用本地模拟服务和测试目录进行三组比较。首次加载分词器可能下载词表。Hermes 可能访问模型元数据服务。
- 旧纠错记录可用 python3 -m regression.replay --ledger 文件路径 --json 单独回放。它只检验历史规则分类器，不能证明实际 Agent 行为改善。

详见 [验证报告与迁移边界](REPORT.md)、[39 项旧补丁清单](evidence/v1-inventory.csv)。
