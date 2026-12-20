# 升级、迁移和回退

日常使用者继续打开官方 Hermes。以下操作由维护者在 **Linux 项目根目录的 Shell** 使用专用普通系统账户执行。先核对 `HERMES_HOME`、版本、工作区、所有权、可用空间和备份。用私有目录保存备份和导出数据，勿上传仓库。

## 从 2.1.0 升级

支持 [981339c](https://github.com/Cyrene963/hermes-patches/tree/981339c0dcd6518e38825024d657592437d17f56) 的原版插件。先退出该账户的专用会话与网关，等待空闲进程退出。检查 `hermes gateway status` 和实际进程。升级器还会检查 `gateway.pid`，发现残留时先核对进程，勿直接删文件。

先在独立的副本上演练，保存原配置、插件与数据库的一致备份。确认目标为原 2.1.0 独立目录后执行。

```bash
umask 077
python3 install.py --home "$HERMES_HOME" --upgrade
python3 install.py --home "$HERMES_HOME" --check
hermes plugins info memory_lite
```

- [升级器](upgrade.py)核对目录标记、文件所有人、旧版文件集和内容摘要，拒绝其他版本、附加插件文件和本地修改。先建立临时安装并核对，再在专用目录的同级位置保留一个私有 `.memory-lite-pre-2.2-*` 备份目录。使用 SQLite backup API 和 `quick_check`，逐行核对已有备忘和用量。
- 旧配置与原模板完全一致时才换成新模板。定制配置保持原样。核对 [profile.yaml](../profile.yaml) 的 `onboarding.profile_build`、`display.prompt_suggestions`、模型、身份与工具设置，不要覆盖已配置的授权信息。新版本默认开启有限的本地提取。要保留纯手工模式，可在首条普通聊天前输入 `/memo auto off`。
- 迁移为数据库增加表。建表过程中抛出错误时回滚事务，并恢复插件与配置。安装过程中机器断电、磁盘故障或有其他程序并发写入时，需要人工核对文件。专用备份只含配置、插件与备忘库，原目录的登录、会话和其他文件留在原地。
- 安装后检查插件为 2.2.0。先用 `/memo list` 和 `/memo find` 本地核对，再恢复原会话。观察模型输入时避免将个人对话和凭据写入调试报告。旧版注入只在可确认来源时从新的出站请求去掉，原会话库不会重写。

### 回退到 2.1

停止专用会话和对应网关，另存当前插件、配置和最新数据库。先在独立副本中恢复同一时间点的旧插件、旧配置和旧数据库，核对 `quick_check`、备忘与用量。保留日后新增的授权和会话。升级后新增的备忘、删除、更正和用量须先人工核对，不得用旧库直接覆盖最新数据。

2.1 不理解新增的项目范围、待确认和关系元数据。直接拿 2.2 的库给 2.1 读，可能把项目字段当作全局关键词。需要保留的内容应经本人复核后仅以旧版手工条目重建。在副本验证后再切回一致的旧版本。2.1 的旧备忘回放问题也会随版本回退。

## 从早期图谱按需迁移

只接收本人有权使用的一个私人命名空间。数据格式参照 V1 的[表定义](https://github.com/Cyrene963/hermes-patches/blob/9e6c10898f06ba404b80002167d0206278ffd4b0/agent/memory_graph/db/models.py)、[行级权限](https://github.com/Cyrene963/hermes-patches/blob/9e6c10898f06ba404b80002167d0206278ffd4b0/db/rls_migration.sql)与[可选敏感等级](https://github.com/Cyrene963/hermes-patches/blob/9e6c10898f06ba404b80002167d0206278ffd4b0/db/security_level_migration.sql)。原库保留不动，先使用可信离线快照。没有旧库时可以跳过本节。

### 导出

用仅有必要读取权限的 PostgreSQL 账户连接快照，沿用原有权限验证。请使用已配置的安全连接方式。不要把密码放进命令、仓库和聊天。在 **Bash** 中指定经确认的私人命名空间。下面创建独立私有工作目录。

```bash
set -e
umask 077
work=$(mktemp -d "$HOME/hermes-import.XXXXXXXX")
read -r -p '私人命名空间 ' ns
psql -X -qAt -v ON_ERROR_STOP=1 -v owner_namespace="$ns" \
  -f migration/export.sql > "$work/graph.memory-export.json"
source_file="$work/graph.memory-export.json"
```

SQL 在只读事务中工作，检测到 V1 的 `set_app_context` 时用非管理员模式绑定本人的命名空间。已绑定其他命名空间时拒绝导出。来源表为 `mg_paths`、`mg_edges`、`mg_memories`、`mg_glossary_keywords`。导出文件可能包含个人信息和不适合召回的内容，务必妥善保管。

已有这四张表的离线 SQLite 副本时，可跳过 `psql`，用同样的私有工作目录和 `ns`，将 `source_file` 设为该副本路径。采用 `mode=ro` 和只读查询。不要传入运行中的用户库、陌生来源或未经认证的远程备份。JSON 文件上限为 64 MiB。

### 预览与写入

```bash
python3 -m migration.v1 "$source_file" --namespace "$ns"
```

只打印候选条数、关系数、附加标签数、跳过原因、容量和是否实际写入。名称、正文和原始标识不输出。先检查这些数字，在本地审阅源内容，确认没有私人敏感材料。只把确认过的结果导入**新建的空白测试目录**。

```bash
python3 install.py --home "$work/staging"
python3 -m migration.v1 "$source_file" --namespace "$ns" --apply-to "$work/staging"
python3 install.py --home "$work/staging" --check
```

- 当前版本唯一且可见、无披露条件的短事实才可迁移。有 `security_level` 时只允许明确标为 `private` 的记录。受限、缺失或循环依赖的上级会阻止相关节点导入。历史废弃版本、占位正文和无法用短触发词表达的条目跳过。占位路径下符合条件的子项可通过完整 URI 检索。
- 保留可接受条目的 URI、部分术语和有效显式关系。每个节点最多 32 个来源标签，短触发词为 2 至 48 个字符。原始身份和节点编号不作为备忘名称，使用稳定摘要。摘要不保证匿名性。超过 512 条拒绝整批写入。需要先在源端缩小到合适的经审查范围。
- 在事务内比对写入、边和标签。重复执行完全一致的导入不会制造重复版本。拒绝与已有备忘直接合并。没有迁移 V1 的访问日志、所有历史快照、完整网页、向量索引、公开区和多用户权限系统。导入内容将遵循单人明文 SQLite 的权限模型。
- 测试目录不会自动替换正在使用的目录。请在隔离环境用相同问题、别名和相邻项目检查召回，再决定是否切换。需放弃迁移时保留原库和当前使用目录，停止使用该测试目录即可。
