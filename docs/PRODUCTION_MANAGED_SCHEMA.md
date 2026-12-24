# 生产数据库初始化与 API 启动（独立修复候选）

原生产 Compose 先由迁移容器运行 bootstrap、alembic、finalize，再由低权限 API 容器启动。旧 API lifespan 再无条件调用 bootstrap，后者会执行 DDL、索引及数据回填；finalize 已撤销 runtime 和 privileged login 的 schema CREATE/所有权，因而 API 启动有既有失败风险。

本候选在 production Compose 的 API 服务显式设置 `DAEP_SCHEMA_MANAGED_BY_MIGRATIONS=true`。迁移服务仍完整执行原有 bootstrap、`alembic upgrade head`、权限 finalize 及备份角色准备；只有它在维护启动阶段拥有初始化权限。已有可选初始管理员密码配置 `DAEP_BOOTSTRAP_ADMIN_PASSWORD` 仅传入迁移服务，仍遵守原 bootstrap 的只填未设置密码的行为。若未设置初始密码，保持原 API token 管理模式，需要通过已有授权管理员治理流程设置 Web 密码。API 容器不接收这份初始密码。

启用迁移管理模式，API lifespan 仅以实际 runtime 和 privileged login 两个既有低权限登录，在 PostgreSQL READ ONLY 事务中验证：

- 与镜像中 Alembic 脚本的唯一 head 精确一致；缺失或不一致拒绝启动。
- 角色身份、无超级用户 / BYPASSRLS / CREATEDB / CREATEROLE / REPLICATION / schema CREATE、无 schema_owner 成员资格、必要认证 ACL。生产模式要求两个数据库连接使用可核对的 TCP 地址和端口，以证明连接同一数据库；Unix socket 缺失地址无法完成该校验。核心表和 FORCE RLS 状态、注册限流表的运行角色隔离。
- 默认活动租户、固定 `member-admin` 的身份字段与哈希格式、原 schema ledger 和 token digest 标记。

不重置管理员密码/Token、不回填旧数据、不追加事件、不扩大数据库权限。管理员正常登录会轮换 Token，正常退出可撤销 Token；API 重启保留真实账号状态，不把当前摘要必须等于初始配置作为启动判据。需要主动重新初始化/轮换初始管理员配置或维护旧数据时，按原部署权限在维护窗口执行迁移任务，而非重启低权限 API。

非 production Compose 的默认启动、显式 bootstrap 函数、开发 seed 方式、readiness 和 worker 服务保持既有行为。不要在独立未迁移数据库上开启此模式；先执行明确的迁移流程。公司上线前应实际验证迁移、数据库权限及两次启动。启用前备份数据库，先在隔离环境进行恢复及重启演练。本文不是公司现场部署凭证。
