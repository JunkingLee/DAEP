# DAEP RC9 Production Backup / Restore Drill

## 目的

本演练用于把现有 Production Compose、PostgreSQL backup/restore 脚本从“代码已具备”推进到“可执行、可记录、可签署”的运营验收。

**本文件不是一次真实生产演练的结果。** 执行前必须准备独立的恢复目标，禁止直接覆盖生产源数据库。

## 前置条件

- 当前代码：release/1.0.0-rc9
- Docker / Docker Compose 可用
- PostgreSQL 17 镜像可拉取
- Backup/restore/verifier 支持 Docker Compose 模式；backup 和 restore 也支持通过 DAEP_BACKUP_DATABASE_URL / DAEP_RESTORE_DATABASE_URL 直接连接隔离 PostgreSQL（需安装与服务端兼容的 PostgreSQL client）
- 已准备生产环境 .env，不能提交到 Git
- DAEP_BACKUP_DIR 指向受保护目录
- 恢复目标必须是同一 PostgreSQL cluster 中独立、空数据库；cluster roles 是全局对象，必须预先存在
- 已完成 DAEP role bootstrap / migrations，目标 cluster 中必须存在 `daep_schema_owner`、`daep_authenticator`、`daep_lifecycle_guard` 等角色
- Restore 使用备份内的原始对象 Owner 和 ACL；不得使用 `pg_restore --no-owner` 或 `--no-privileges`
- Restore 后只修复 public schema owner 与应用所需 DML/USAGE grants，不得把表/序列转交给 `daep_privileged_login`，也不得授予该角色 schema CREATE
- 已获得数据库恢复授权
- 已确认磁盘空间足够

## 集群级角色与 globals SQL 处理（重要）

`backup_postgres.sh` 会同时生成 custom-format 数据库 dump 和 `*-globals.sql`，并把两者的 SHA-256 写入同一个 sidecar。当前 `restore_postgres.sh` **只恢复数据库 dump，不会自动执行 globals SQL**。这是有意的安全边界：globals 文件可能包含角色属性、角色成员关系及密码 verifier，不能在目标集群上未经审查直接以高权限执行。

执行恢复前按以下规则处理：

1. **同一 PostgreSQL cluster 内恢复**：确认源数据库仍在该 cluster，且 `daep_bootstrap`、`daep_runtime`、`daep_privileged_login`、`daep_privileged`、`daep_schema_owner`、`daep_authenticator`、`daep_lifecycle_guard` 等所需角色已存在；不要重复导入 globals SQL。
2. **恢复到独立 PostgreSQL cluster**：先通过受控的基础设施/数据库角色配置流程创建与当前版本匹配的 DAEP 角色及属性，再创建空目标数据库。应逐项审查 globals SQL，仅迁移明确批准的角色定义和成员关系；不得盲目恢复源集群的 SUPERUSER、CREATEDB、CREATEROLE、LOGIN、密码 verifier 或其他无关角色权限。
3. 在目标数据库执行恢复后，必须运行本文件第 6 节的验证脚本。若角色缺失、Owner/ACL 不匹配或验证失败，应停止切换流量并修复目标环境，不得通过 `--no-owner`、`--no-privileges` 或把对象转交给高权限登录角色来绕过。
4. globals SQL 与 dump 一样属于敏感备份材料：限制访问、加密存储、纳入保留策略，并验证 sidecar 中两个文件的 checksum。不得将其提交到 Git 或贴入工单。

记录恢复目标属于“同一 cluster”还是“独立 cluster”、角色准备方式及审批证据；这属于 OPS-05 的必要证据。

## 1. 启动 Production Compose

配置检查：

~~~bash
export DAEP_COMPOSE_FILE=compose.production.yaml
docker compose -f "$DAEP_COMPOSE_FILE" config --quiet
~~~

启动：

~~~bash
docker compose -f "$DAEP_COMPOSE_FILE" up -d
docker compose -f "$DAEP_COMPOSE_FILE" ps
~~~

等待：

~~~bash
docker compose -f "$DAEP_COMPOSE_FILE" exec -T daep-api   python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/readyz", timeout=5)'
~~~

## 2. 记录源数据库基线

执行前记录 PostgreSQL version、Alembic head、数据库对象数量、项目数量、成员数量、任务/需求数量。

## 3. 执行 Backup

~~~bash
export DAEP_BACKUP_DIR=/protected/path/daep-backups
./scripts/backup_postgres.sh
~~~

必须产生 dump、globals SQL 和 SHA-256 sidecar，并验证 dump 非空、pg_restore --list 成功、SHA-256 成功、权限为 0600。

记录 backup 开始/结束时间、dump 大小、checksum 和执行耗时。

## 4. 准备空恢复数据库

CI 会在 PostgreSQL 17 服务中执行完整 round-trip：从已迁移的 `daep_ci` 执行 `scripts/backup_postgres.sh`，创建固定名称的 `daep_restore_ci_target` 空库，再通过 `scripts/restore_postgres.sh` 恢复并执行 `scripts/verify_restored_postgres.sh`。该 CI 目标只存在于一次性服务容器中，不连接生产环境，也不删除源数据库。

对于独立 PostgreSQL 测试实例，可设置 `DAEP_BACKUP_DATABASE_URL` 执行直连备份；恢复时必须同时设置 `DAEP_RESTORE_DATABASE_URL`、`DAEP_RESTORE_DATABASE`、`DAEP_SOURCE_DATABASE` 和人工确认变量。脚本会核对连接 URL 实际连接的数据库名、源/目标库名和目标库空状态。

~~~bash
docker compose -f "$DAEP_COMPOSE_FILE" exec -T postgres   psql -U daep_bootstrap -d postgres -v ON_ERROR_STOP=1   -c 'CREATE DATABASE daep_restore'
~~~

确认恢复目标为空后：

~~~bash
export DAEP_RESTORE_DATABASE=daep_restore
export DAEP_BACKUP_FILE=/protected/path/daep-backups/daep-<timestamp>.dump
export DAEP_CONFIRM_RESTORE=YES
~~~

## 5. 执行 Restore

~~~bash
./scripts/restore_postgres.sh
~~~

恢复脚本必须拒绝 checksum 不匹配、backup 不存在、非空目标、source database 与 restore database 相同、未设置 DAEP_CONFIRM_RESTORE=YES 等危险情况。恢复时必须保留 dump 中的对象 Owner 与 ACL；如果目标 cluster 缺少原始 role，恢复应失败关闭，而不是以 bootstrap 或 privileged login 身份重建安全敏感对象。

记录 restore 开始/结束时间、restore 耗时、dump 大小、PostgreSQL 日志异常和是否出现 partial restore。

## 6. 验证恢复数据库

~~~bash
# Compose 模式：使用 postgres 服务容器中的 daep_bootstrap 连接
./scripts/verify_restored_postgres.sh

# CI / 独立测试实例也可直接连接（需设置 DATABASE_URL 供 Alembic 读取）
# export DAEP_RESTORE_DATABASE_URL=postgresql://...
# export DAEP_RESTORE_DATABASE=<isolated_database_name>
# ./scripts/verify_restored_postgres.sh
~~~

必须 PASS：

- Alembic revision 与当前代码 head 一致
- 核心表存在
- 核心表全部启用 forced RLS
- 所有 public 普通表和分区表（排除 alembic_version）均启用并强制 RLS，且至少存在一条 RLS policy
- daep_authenticate_member 为 SECURITY DEFINER
- runtime role 不具备 bypass RLS
- privileged login 角色边界正确
- privileged membership 正确

## 7. 应用级恢复验证

在隔离环境使用恢复数据库启动应用，至少验证：

- /readyz
- /health
- /api/v1/projects
- 成员鉴权
- 项目读取
- 需求读取
- 任务读取
- 治理读取
- RLS 隔离
- Workflow / Gate
- Work Package
- Agent registry / project_agents
- outbox / inbox / message

## 8. 回滚与清理

本演练默认不切换生产流量。

验证结束后删除隔离恢复数据库：

~~~bash
docker compose -f "$DAEP_COMPOSE_FILE" exec -T postgres   psql -U daep_bootstrap -d postgres -v ON_ERROR_STOP=1   -c 'DROP DATABASE daep_restore'
~~~

备份文件按组织保留策略归档，不得因为演练完成而删除唯一备份。

## 9. 证据记录

| 项目 | 结果 | 证据 |
|---|---|---|
| Compose config | ☐ | command output |
| Production startup | ☐ | compose ps |
| Readiness | ☐ | /readyz |
| Source DB baseline | ☐ | SQL output |
| Backup | ☐ | backup log |
| Checksum | ☐ | sha256 output |
| Empty target | ☐ | SQL output |
| Restore | ☐ | restore log |
| Alembic verification | ☐ | verify output |
| RLS verification | ☐ | verify output |
| Application verification | ☐ | API output |
| Cleanup | ☐ | SQL output |

## 10. 通过标准

只有以下全部满足，才可以把 Operations Ready 标记为 PASS：

1. backup 成功并可读取；
2. checksum 成功；
3. restore 到独立空数据库成功；
4. restored DB verification 全部 PASS；
5. 恢复后的应用能够启动并访问核心 API；
6. RLS、角色边界和 Alembic revision 正确；
7. 有完整的耗时、日志和证据记录；
8. 没有修改生产源数据库或生产流量。

## 当前状态

**待真实环境执行。**

仓库已经提供：

- compose.production.yaml
- scripts/backup_postgres.sh
- scripts/restore_postgres.sh
- scripts/verify_restored_postgres.sh
- scripts/production_smoke.sh

下一阶段是实际执行演练并把结果填回发布签署记录。
