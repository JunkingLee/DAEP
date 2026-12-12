# DAEP 数据库运行标准

**适用分支：** `release/1.0.0-rc9`

## 1. 唯一数据库标准

DAEP 的应用数据库统一使用 **PostgreSQL 17**。

该标准适用于：

- API 服务；
- Workflow 执行中心及执行持久化；
- Agent 执行与 Worker；
- Requirement / Task / Artifact / Approval 等业务数据；
- 多租户隔离与 RLS；
- Alembic 数据库迁移；
- CI 自动化测试；
- 本地开发与浏览器验收；
- 生产备份、恢复与运行验证。

## 2. 运行时原则

1. 应用只接受 PostgreSQL 数据库连接配置。
2. 数据库连接失败必须显式失败，不允许自动切换数据库实现。
3. 业务 SQL 必须遵循 PostgreSQL 语义，不允许维护第二套数据库方言适配层。
4. Schema 变更统一通过 Alembic 管理。
5. 本地、CI、生产环境尽量保持相同的数据库引擎与事务语义。
6. 涉及锁、事务、RLS、JSON、唯一约束、序列、触发器或权限边界的测试，必须在 PostgreSQL 上验证。

## 3. 测试原则

数据库相关测试不得通过另一种数据库实现来模拟生产行为。

测试环境应：

- 使用独立的 PostgreSQL 测试数据库；
- 在测试前执行 Alembic migration；
- 每个测试或测试批次保持确定性的隔离与清理；
- 覆盖生产环境实际使用的事务、锁、RLS 和约束行为。

## 4. CI 门禁

CI 至少应验证：

- PostgreSQL migration 全量通过；
- API 核心行为测试通过；
- Workflow / Agent execution persistence 测试通过；
- RLS / tenant isolation 测试通过；
- backup / restore 验证通过；
- Web E2E 使用与生产一致的 API 数据库语义。

## 5. 架构约束

DAEP 是 Agentic Engineering Control Plane，不负责替换企业已有的 GitLab、TAPD、CI/CD 等系统。

数据库层只负责 DAEP 自身的业务状态、授权、执行记录、交付证据索引、审核和审计数据。外部系统的文件、代码和交付物本体仍由对应系统承载。

> **结论：PostgreSQL 17 是 DAEP 当前唯一数据库运行标准。**
