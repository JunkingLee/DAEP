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

## 备份数据库身份与权限边界（重要）

当前版本已将生产备份从 bootstrap 超级用户切换为专用数据库角色：

- `daep_backup` 由 `deploy/postgres/01-create-app-roles.sh` 在全新 PostgreSQL 数据卷初始化时创建。
- `deploy/postgres/ensure-backup-role.py` 在每次生产 migrate 阶段幂等创建/更新该角色，因此已有数据卷升级后也会补齐角色并同步密码。
- 该角色明确设置为 `NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOREPLICATION BYPASSRLS`，不加入 `pg_read_all_data` 等集群级预定义数据角色；仅在 DAEP 数据库的 `public` schema 获得 USAGE、现有表/序列的 SELECT，以及由 `daep_bootstrap` 创建的新表/序列的默认 SELECT 权限。不授予应用服务角色，也不使用 `daep_runtime` 或 `daep_privileged_login` 执行备份。
- `BYPASSRLS` 是为了在启用 `FORCE ROW LEVEL SECURITY` 的租户表上导出完整数据。它是专用备份身份的明确能力，不代表该角色是超级用户。
- **连接范围说明**：PostgreSQL 默认通常向 `PUBLIC` 授予数据库 `CONNECT` / `TEMPORARY`。当前配置显式授予 DAEP 数据库 `CONNECT`，但不会全局撤销 `PUBLIC` 的连接权限；因此在默认数据库 ACL 下，`daep_backup` 可能仍能连接同集群的其他数据库。本次权限边界保证它没有其他数据库的对象读取权限（CI 已验证能连接但不能读取测试表），不应将其描述为“无法连接其他数据库”。若部署要求连连接都禁止，应由 DBA 对目标数据库配置专属 ACL 或 `pg_hba.conf` 规则，避免为了单个账号全局撤销 `PUBLIC CONNECT` 而影响其他服务。
- `scripts/backup_postgres.sh` 的 Compose 路径使用 `daep_backup`；直连路径要求 `DAEP_BACKUP_DATABASE_URL` 指向该专用角色。
- globals 导出使用 `pg_dumpall --globals-only --no-role-passwords`，保留角色/权限清单但不导出角色密码 verifier。globals 文件仍属于敏感运维材料，必须加密并限制访问。

**PostgreSQL 17 CI 已验证的范围**：

1. 专用角色能够导出启用 FORCE RLS 的测试表中两个租户的数据；在同一集群的另一个数据库中不能读取测试表数据。
2. `pg_dumpall --globals-only --no-role-passwords` 能以该身份生成角色清单，且输出不含角色密码字段。
3. 角色不能创建数据库或创建其他角色，且不是超级用户、不能创建数据库/角色、不能复制。
4. 角色初始化脚本可重复执行；现有数据库卷可在 migrate 阶段补齐/更新角色，并清除历史 `pg_read_all_data` / `pg_write_all_data` 成员关系。
5. 完整备份/恢复 round-trip 与原有 PostgreSQL 17 安全回归仍在 CI 中执行。

**尚未完成的生产验收**：

- CI 证明隔离 PostgreSQL 17 环境中的角色与备份行为，不等于真实生产环境的凭据轮换、Secret 注入、备份调度、网络限制或平台权限已验收。
- 不得把 `DAEP_BACKUP_DB_PASSWORD` 或 `DAEP_BACKUP_DATABASE_URL` 注入 API/Worker；只应提供给受控迁移任务及备份作业。
- 直连备份 URL 必须使用 `daep_backup`，不可复用 `daep_bootstrap`、`daep_runtime` 或 `daep_privileged_login`。
- 目标集群恢复前仍需按受控流程准备所有原始 Owner/ACL 所需角色；`restore_postgres.sh` 不会自动执行 globals SQL。
- 仍需在真实生产部署中验证备份身份的连接范围、Secret 管理、加密/异地不可变副本、保留策略、告警和实际恢复演练。

**结论**：仓库代码和 PostgreSQL 17 CI 已实现并验证专用备份身份的基本权限边界；OPS-04 仍须等待生产平台控制及真实备份/恢复证据，不能仅凭 CI 标记 PASS。

## 生产备份保护策略（OPS-04）

本仓库脚本负责生成 PostgreSQL custom-format dump、cluster globals SQL 和 SHA-256 sidecar；它**不负责加密、异地传输、对象存储、保留期清理或备份调度**。当前脚本中的 `umask 077` 和 `chmod 600` 仅提供本机文件权限保护，不等于静态加密，也不能单独满足生产备份要求。不得把 CI round-trip 当作生产备份策略已验收。

生产启用前，运维负责人必须在部署平台/备份平台落实并记录以下控制：

1. **加密**：备份目录所在磁盘/卷必须启用静态加密；复制到对象存储或异地介质时必须使用 TLS，并启用服务端加密或客户端信封加密。密钥由 KMS/Secret Manager 管理，访问与轮换受审计；恢复演练必须验证授权人员能够取回密钥并解密。dump、globals SQL、checksum sidecar 均属于同一敏感备份集。
2. **最小权限**：备份执行身份只获得完成 dump/globals 导出所需的数据库权限；备份目录和对象存储桶仅向备份服务账号及明确授权的恢复人员开放。禁止公开读、共享通用管理员凭据或把备份挂载到 API/Worker 容器。恢复权限与日常备份写入权限分离。
3. **异地与抗删除**：至少保留一份位于生产故障域之外的加密副本；生产账号被攻陷时，攻击者不能同时删除所有备份。对象锁/WORM 或等效不可变保留应由备份平台配置，并定期验证副本可读。
4. **保留与清理**：由业务负责人批准 RPO/RTO 和法定/合同保留要求，再配置自动保留策略。若尚无组织标准，可将“每日备份保留 35 天、每月归档保留 12 个月”作为待审批的初始建议，不得视为已批准的默认承诺。清理任务必须先确认至少存在满足策略的有效异地副本，不能只按文件年龄删除唯一可恢复副本。
5. **调度与监控**：由受控调度器执行备份；监控最近成功备份时间、任务失败、备份大小异常、checksum 失败、异地复制延迟、存储容量和密钥可用性。失败告警必须到达值班人员，且有处理记录。
6. **可恢复性**：按组织批准的频率在隔离环境恢复加密后的真实备份副本。至少记录源版本、备份时间、密钥版本标识（不得记录密钥值）、dump/globals checksum、解密结果、恢复耗时、验证结果及执行人。备份文件与解密后的临时文件都应限制权限，并在演练后按安全流程清理。

**当前实现边界**：

- 已实现：先在备份目录内权限受限的临时目录生成 dump 与 globals SQL；校验两者可读性、globals 不含密码字段、生成 SHA-256 sidecar 后再发布正式文件；导出失败时清理临时产物，并拒绝覆盖同秒同名备份；正式文件权限为 0600。CI 对失败清理、成功校验、权限和时间戳冲突有回归覆盖。
- 未由仓库脚本实现：加密/解密、异地复制、不可变存储、自动保留清理、调度、告警。
- 因此 OPS-04 在部署平台证据齐全前保持“待执行”；不得仅凭脚本成功或 CI 成功标记 PASS。

OPS-04 证据至少包括：批准的 RPO/RTO、备份频率与保留表、加密和密钥管理配置证明、备份/恢复角色权限、异地副本位置与不可变策略、最近成功备份记录、告警测试结果。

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
