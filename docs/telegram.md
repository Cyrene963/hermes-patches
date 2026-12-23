# Telegram 私聊与记忆隔离

[中文首页](../README.md) · [English](#english) · [技术细节](../ARCHITECTURE.md#多人共享) · [Hermes 官方 Telegram 文档](https://hermesagent.com/docs/user-guide/messaging/telegram)

如果你和朋友都想长期记录日记、做个人复盘，**建议各自部署一套**。只想在同一个机器人里各自聊项目、记小备忘，且彼此信任管理员时，才考虑可信成员模式。

| 你关心的范围 | 在同一个机器人上 |
|---|---|
| 备忘存在哪 | 所有者使用本机主库。其他每人按 Telegram 数字用户 ID 的摘要分配一个独立 SQLite 文件。昵称、头像和消息里自称的身份不决定读哪一份库 |
| 谁能看到对话 | 各人和机器人单独私聊。正常对话分别续接。Hermes 的会话、日志和备份仍由同一安装环境管理，有文件权限的管理员可以接触这些内容 |
| 谁能读哪些记忆 | 每人有自己的小备忘、图谱、向量、版本和用量记录。`/memo save` 原话、`/memo source`、`/memo cases`、`/memo deep` 等个人档案功能只给所有者 |
| 可以一起工作吗 | 默认不共享备忘。所有者能按项目、收件人和版本授予少量只读技术字段。修改后要重新授权 |
| 工具权限会变化吗 | 可信成员模式的 Telegram 只支持文字和 `/memo`，包括所有者。不开群聊、文件、终端或一般网关命令。本机 CLI 仍由所有者控制 |
| 费用能分开吗 | 每人可查 `/memo usage` 的本地计数，实际请求由同一网关的模型配置处理。没有独立账单、每人硬限额或自动分配的模型账号 |

**数据仍为明文。** 管理员能读库，拥有本机文件或终端工具的操作者也可能读到同一账户的其他资料。向模型发送的消息和摘录还受提供方的数据政策约束。共享前先让朋友知情，明确谁能管理数据、怎么删除以及由谁承担费用。

个人 ChatGPT 授权只给账号本人用。请勿将个人登录、OAuth 凭据或订阅作为朋友的共用账号。共享环境应使用你有权向成员提供的模型服务，例如获准多人使用的本机模型。见 [OpenAI 账号共享说明](https://help.openai.com/en/articles/10471989-openai-account-sharing-policy)和[本机模型配置](guide.md#没有-sol-或-astra-时)。

## 先接本人私聊

在已安装插件的同一专用账户、同一 `HERMES_HOME` 的**服务器 Shell** 操作。还没有部署时先看[安装手册](guide.md#维护者安装)。切勿把授权码、二维码截图、机器人令牌或配置发到聊天、仓库和问题报告里。

1. 运行 `hermes plugins info memory_lite` 核实 `3.1.0` 和 `enabled`，再运行 `hermes`，确认普通问题能得到回答。首次需要模型登录时，按[登录说明](guide.md#已安装时怎么用)操作。
2. 退出当前交互，在服务器 Shell 运行 `hermes gateway setup`。选 Telegram，按向导用 Automatic 扫码确认或在本机填写已有机器人的令牌。只放行自己的**数字用户 ID**，先核对身份。关闭群聊和放行所有人。
3. 运行 `hermes gateway status`。如已有同一机器人在运行，请先确认由哪一个网关负责。只有未运行时才用 `hermes gateway run` 前台试用。前台进程要保持运行。
4. 在 **Telegram 本人私聊** 发 `/memo status`，然后发 `/memo bridge marker31 云杉九号`。收到回执后，在同一服务器的 **Hermes 输入框** 发 `/memo find marker31`。应看到“云杉九号”。这验证跨端备忘读取，普通问答还要另试一轮。

用新测试资料或未使用过的名称。出现同名冲突要先查看，别覆盖旧备忘。用 `/memo list` 核对名称和版本。如果示例显示 `bridge@7`，只在确认是本次测试项后发 `/memo forget bridge 7` 清理。请换成自己的实际版本。

## 可信成员模式

适用范围为 **2 到 8 人，包含所有者**，每人单独和同一个 bot 私聊。默认单人模式只接受白名单中恰好一个有效数字 ID。只加第二个 ID 会让插件拒绝 Telegram 消息。只改成员名单也不够。插件必须已正常加载，才能执行这些检查。

先用新的测试目录和虚构内容验收。修改已有实例前，停止对应的专用会话和网关，备份配置、成员库、授权与会话。确定已有的模型授权适合多人使用。**不要把朋友直接加进保存了私人历史的个人实例。**

下面示例中的 `111` 和 `222` 只是演示数字。由管理员在网关的私有 `config.yaml` 中合并相应字段。请保留原有的 `llm`、`local_chat`、语言、模型和其他设置。不要复制第二个同名 YAML 键或整段覆盖配置。

```yaml
plugins:
  enabled: [memory_lite]
  entries:
    memory_lite:
      settings:
        team:
          owner: lin
          members:
            lin: "111"
            mei: "222"
platform_toolsets:
  telegram: []
telegram:
  group_policy: disabled
  unauthorized_dm_behavior: ignore
```

在同一网关的私有 `.env` 或对应配置来源里设定相同的两个 ID。请把以下内容填入配置文件。

```dotenv
TELEGRAM_ALLOWED_USERS=111,222
TELEGRAM_ALLOW_ALL_USERS=false
GATEWAY_ALLOW_ALL_USERS=false
```

- 数字 ID 必须唯一，顺序无关。所有者必须在成员表里。格式错误或两份名单不一致时，插件拒绝 Telegram。不要用显示名称代替数字 ID，也不要打开全局放行、群组授权或其他宽泛的准入规则。
- 首次通过身份检查的私聊会绑定**已配置的所有者**和本机库。保留原所有者，修改别名不会把库转给新人。更换所有者请用新目录。
- 重新启动专用会话和相应网关，核实插件启用、实际使用的名单和工具设置。`hermes gateway status` 单独不能证明访问已隔离。
- 对隐私要求高时分开使用系统账户、`HERMES_HOME`、机器人、网关和模型授权。若双方需要互相独立于管理员，选择各自控制的机器或服务。

## 两个人怎样核对隔离

先在空的测试环境做。若跟着上节测试过 `bridge`，请核对并清掉自己的测试项或换用一个新查找词。**各自在自己的 Telegram 私聊** 单独发送下列指令。相同的备忘名称和查找词是刻意安排的。命令返回的结果来自插件，可以独立于回答模型判断。

| 操作 | 所有者 | 朋友 |
|---|---|---|
| 各自写入 | `/memo paircheck marker31 松果甲七` | `/memo paircheck marker31 海螺乙八` |
| 各自查找 | `/memo find marker31` | `/memo find marker31` |
| 应该只看到 | 松果甲七 | 海螺乙八 |
| 重启测试网关后 | 用 `/memo list` 核对原记录 | 用 `/memo list` 核对原记录 |
| 朋友删掉自己的测试条目后 | 再查应仍有“松果甲七” | 测试条目不再列出 |

朋友删除前核对自己收到的版本。例如 `paircheck@1` 对应 `/memo forget paircheck 1`。随后所有者用自己的实际版本清理。验证时不要把对方的测试词放进自己的提问。**如果任一方看到对方的私人条目，停止共享，检查账户、目录和名单，不继续导入。** 旧回复中出现过的内容可能仍留在聊天历史。

[三人模拟测试](../regression/probe_team.py)还检查群聊拒绝、工具、所有者与成员的同名项目、只读共享、撤回和本机接续。模拟服务核对的是实际请求和命令回执。真实 bot、设备和运维设置需要单独验证。

## 分享一项技术事实

所有者先用 `/memo graph 星舟` 看清项目中的技术字段，再考虑 `/memo share 星舟 mei`。一次授权会分享该项目当前所有符合条件的技术标签，例如数据库、语言或框架。不会把整段日记、进度说明或写作偏好作为共享字段发布。双方用 `/memo shared` 核对。

所有者用 `/memo unshare 星舟 mei` 撤回未来读取。更改已分享的版本后需要重新授权。已送达的文字、已有对话和旧备份无法收回。移除成员时要同步修改两份名单、检查授权并按约定处理旧库和历史。删除名单项不会自动删除资料。

---

## English

[English overview](../README.en.md) · [Owner setup](guide.en.md#install-in-an-isolated-profile) · [Official Telegram guide](https://hermesagent.com/docs/user-guide/messaging/telegram)

**Use separate deployments for two full personal assistants.** A shared bot is suitable for a small group that trusts the administrator and needs private notes in separate DMs. The plugin stores each member's notes, graph, vectors, revisions and usage in a separate SQLite file, keyed by a digest of the Telegram numeric user ID. The owner's CLI and owner DM share the owner notebook. Conversation histories are separate in normal use. The operator can still access host data and plaintext backups.

Only the owner has the quote archive, decision journal and additional archive review. In team mode, everyone on Telegram, including the owner, gets text and `/memo` only. Local CLI tools retain their operating system permissions. One gateway uses a common model configuration. Plugin counts do not give each person a separate provider login, bill or hard cap. Agree on administration, retention and costs before sharing. Use a model service you are authorized to provide to the group. Keep [personal OpenAI accounts](https://help.openai.com/en/articles/10471989-openai-account-sharing-policy) private.

### Connect the owner first

Use the same isolated account and `HERMES_HOME`. In your **server shell**, check `hermes plugins info memory_lite` for version 3.1.0 and enabled status. Test a normal reply in `hermes`. Run `hermes gateway setup`, select Telegram and complete the official wizard privately. Allow only your verified numeric user ID. Disable groups and open access. Check `hermes gateway status`. Run `hermes gateway run` in the foreground only if the bot is not already served. Keep it running for the trial.

Send `/memo status`, then `/memo bridge marker31 spruce-nine` in the **owner DM**. In the **Hermes CLI** on the same server, send `/memo find marker31`. Check the saved version with `/memo list` before removing your test note.

### Add a trusted member

Use a fresh test home before involving personal data. Stop the relevant sessions and gateway, back up the configuration and data, and merge the [two-person YAML and environment example](#可信成员模式) into that private profile. Keep existing language, model and provider settings. Replace both example IDs. Use 2 to 8 people including the owner, with unique numeric IDs. Each alias must start with a lowercase ASCII letter, use only lowercase letters, digits, underscores or hyphens and contain at most 24 characters.

The team roster and `TELEGRAM_ALLOWED_USERS` must match exactly as sets. Keep both allow-all flags off and Telegram tools empty. Adding a second ID to a single-owner profile alone causes the plugin to reject DMs. The first verified DM binds the configured owner to the local notebook. Keep that owner unchanged. Use a new home for a new owner. Restart the relevant sessions and gateway, verify the plugin loaded and check behavior before sharing.

### Test with fictional data

In separate **Telegram DMs** on a clean test instance, have the owner send `/memo paircheck marker31 pine-seven` and the member send `/memo paircheck marker31 shell-eight`. Each sends `/memo find marker31` and should see only their own value. Restart the test gateway. Check `/memo list` on both sides. If the member's receipt says `paircheck@1`, the member can remove it with `/memo forget paircheck 1`. Use the actual revision. The owner's note should remain. Stop the trial if private data crosses between the two DMs.

The owner can inspect a project's technical fields with `/memo graph Orion`, grant all eligible current tags to one member with `/memo share Orion mei` and revoke them with `/memo unshare Orion mei`. Check `/memo shared` on both sides. Edits require a fresh grant. Withdrawal cannot erase messages or backups. Removing a member's access does not delete their data. The [three-person test](../regression/probe_team.py) uses simulated services and checks actual outgoing requests.
