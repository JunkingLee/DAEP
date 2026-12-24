# DAEP 本地开发与验证手册

> 适用分支：`release/1.0.0-rc9`。本文用于开发机启动和功能验证，不是生产部署指南。

## 1. 环境要求

- Docker Desktop（或 Docker Engine）及 Docker Compose v2。
- Git。
- 推荐至少 4 核 CPU、8 GB 可用内存和 10 GB 可用磁盘空间。
- 默认使用 PostgreSQL 17 容器；首次构建需要联网下载基础镜像和 npm / Python 依赖。

本地验证不需要配置 OIDC、TAPD、GitLab 或外部 Agent Runtime。DAEP 的外部 Agent Runtime 默认不启用；TAPD / GitLab 集成也不属于本轮本地启动前置条件。

## 2. 获取代码

```bash
git clone https://github.com/JunkingLee/DAEP.git
cd DAEP
git checkout release/1.0.0-rc9
git pull --ff-only
```

确认当前分支：

```bash
git branch --show-current
git log -1 --oneline
```

## 3. 配置本地环境

```bash
cp .env.example .env
```

编辑 `.env`，至少替换以下变量。注意：管理员首次登录使用用户名密码，`DAEP_ADMIN_TOKEN` 是平台内部引导凭据，不是 Web 登录密码：

| 变量 | 用途 | 要求 |
|---|---|---|
| `DAEP_ADMIN_TOKEN` | 平台内部引导凭据 | 独立随机字符串，至少 32 字符；不要拿它登录 Web |
| `DAEP_WORKER_TOKEN` | Worker 服务凭据 | 独立随机字符串，至少 32 字符，不能与 Admin Token 相同 |
| `DAEP_BOOTSTRAP_ADMIN_PASSWORD` | 首次 Web 管理员登录密码 | 12～256 字符；首次启动前设置 |
| `DAEP_POSTGRES_PASSWORD` | 本地 PostgreSQL 密码 | 独立随机密码 |

本地 RC8 Compose 会将同一个本地数据库账号用于应用的常规连接和特权操作连接，以降低开发环境配置复杂度。这只适用于本地验证；生产部署必须使用 `compose.production.yaml` 的独立数据库角色和密码。

首次启动会创建内置平台管理员账号：

- 用户名：`admin`
- 密码：你在 `.env` 中设置的 `DAEP_BOOTSTRAP_ADMIN_PASSWORD`

后端仅在管理员账号尚无密码哈希时写入该初始密码；已有密码不会被每次重启覆盖。请在首次登录后通过个人资料页面修改密码，并妥善保管。不要把实际密码贴到聊天、提交到仓库或写入截图。

以下配置在本地验证时可以保持未配置：OIDC、Broker Webhook、TAPD、GitLab、`DAEP_AGENT_RUNTIME_URL`、`DAEP_AGENT_RUNTIME_TOKEN`。不要把真实生产凭据提交到 Git。

## 4. 数据库运行边界

DAEP 的唯一应用数据库运行时为 PostgreSQL 17。应用启动、API、Worker、Workflow 执行、迁移、RLS、备份恢复和本地验证均以 PostgreSQL 为准。

- `DATABASE_URL` 必须指向 PostgreSQL；配置缺失或错误时直接失败，不允许自动切换数据库实现。
- 数据库结构由 Alembic 管理，应用运行时不得自行维护第二套数据库方言或兼容层。
- 本地开发、CI 和生产环境必须保持相同的数据库语义；本地验证优先使用 Compose 提供的 PostgreSQL 17。
- 测试如需数据库，必须使用 PostgreSQL 测试实例，并验证事务、锁、RLS、JSON、唯一约束等生产语义。

## 5. 检查并启动

```bash
docker compose -f docker-compose.rc8.yaml config
docker compose -f docker-compose.rc8.yaml up --build -d
```

首次构建可能需要数分钟。查看容器状态：

```bash
docker compose -f docker-compose.rc8.yaml ps
docker compose -f docker-compose.rc8.yaml logs --tail=200 daep-api
```

等待 `postgres` 和 `daep-api` 变为 healthy。API 容器启动时会执行核心 schema bootstrap 和 `alembic upgrade head`；数据库统一使用 PostgreSQL 17。

## 6. 打开系统

| 地址 | 用途 |
|---|---|
| `http://localhost:8000/` | DAEP Web（唯一前端入口，基于 web2.0） |
| `http://localhost:8000/docs` | FastAPI Swagger 文档 |
| `http://localhost:8000/health` | API 健康状态 |
| `http://localhost:8000/readyz` | API 与数据库就绪状态 |

快速检查：

```bash
curl -fsS http://localhost:8000/health
curl -fsS http://localhost:8000/readyz
curl -fsSI http://localhost:8000/
```

预期：`/health` 返回 `status=ok`，`/readyz` 返回 `status=ready`，`/` 返回 HTTP 200。

## 7. 可选后台 Worker

仅当你要验证 Outbox 投递、Worker 队列或 Agent Execution Worker 时，再启动 broker profile：

```bash
docker compose -f docker-compose.rc8.yaml --profile broker up --build -d
docker compose -f docker-compose.rc8.yaml logs -f daep-worker
```

注意：启动 Worker 不代表真实外部 Agent Runtime 已接入。没有配置并验证外部 Runtime 时，Worker 只处理已配置的 Outbox / 提醒任务，不会领取 Agent Execution；不能将 Worker 在线等同于 Agent 已执行任务。

### 可选：接入外部 Agent Runtime

本地默认不配置 Runtime 时，Workflow 执行中心只展示 Orchestrator 生成的执行计划和队列状态。当前没有内置的 Agent 模拟器；不要把 PLANNED 状态或空队列误认为 Dry Run 已完成。

如需验证真实 Worker 协议：

1. 准备实现 `daep.agent-execution.v1` 的可信 Runtime HTTPS 服务；仅 localhost 开发端点允许 HTTP。
2. 在根目录 `.env` 中设置 `DAEP_AGENT_RUNTIME_URL` 和独立的 `DAEP_AGENT_RUNTIME_TOKEN`（至少 32 字符）。不要复用 Worker/Admin Token。
3. 重启可选 Worker：`docker compose -f docker-compose.rc8.yaml --profile broker up --build -d daep-worker`。
4. 检查 `docker compose -f docker-compose.rc8.yaml logs -f daep-worker`，确认 Worker 领取执行、按租约续约、读取授权上下文并回报结果。
5. 回到执行中心核对 Worker ID、真实终态回报和事件记录。Worker 回报 SUCCEEDED 后，Artifact 仍须由授权人员逐个审核。

Runtime 请求协议、上下文范围和响应格式见 `daep_worker/README.md`。未配置 Runtime 时，无需启动 Worker 来验证纯 Workflow 配置、阶段流转和人工审核。

## 8. 首次登录后的初始化

首次登录后默认进入“项目总览”。如果当前租户还没有项目，页面会提供“创建第一个项目”入口：

1. 使用 `admin` 登录后，先在项目总览创建项目；创建成功后系统自动切换到该项目，创建者成为项目 Owner。
2. 项目成员账号与项目角色是两件事：平台管理员在“用户与租户”中创建人类账号；进入项目总览后，项目 Owner / Manager 可打开“项目成员与角色”，将同租户账号加入项目并分配项目角色和工作职责。不要把平台角色（admin / manager / member）误当成项目角色；工作职责仅描述分工，不授予任何操作权限、审批权或任务派发资格。
3. 新建平台成员时，必须设置登录用户名（可自动生成）和初始密码；密码至少 12 位。创建成功后界面会显示一次性 API Token，该 Token 不是 Web 登录密码。
4. 首次验证可先由项目 Owner 自己完成需求、Task 和 Workflow 配置；不必为了启动流程先创建多个测试账号。
5. 登录后可从右上角“个人资料与密码”修改管理员密码。

平台账号管理与项目成员管理分属两个入口：“用户与租户”创建账号；项目总览中的“项目成员与角色”负责项目成员关系。Owner 角色仅平台管理员可直接授予，项目经理角色仅 Owner 或平台管理员可授予；现有成员角色变更需走角色变更申请。
## 9. 从项目初始化到第一个 Workflow Run

请按这个顺序操作，避免在没有流程快照时就创建任务：

1. 创建项目并确认当前项目已切换到新项目。
2. 进入“治理与门禁”→“流程模板库”，选择适合项目的模板并点击“一键应用模板”。模板应用会同时写入阶段配置和推荐质量策略；可在“当前流程”检查阶段顺序、节点类型和回退目标。
3. 创建至少一条正式需求，并补充验收标准。需求分析/评审阶段的人审结论通过后，再创建正式需求；不要把 Agent 的分析草稿当成已审核需求。
4. 在“工作与看板”中基于该需求创建 Task。**创建 Task 时，后端会在同一业务操作中读取项目当前 Workflow 配置并创建首个 Workflow Run**，Run 会保存当时的 Workflow 快照，从首阶段开始。因此，建议先应用并确认模板，再创建用于验证的 Task。
5. 进入“Workflow 执行中心”，按 Task 标题找到自动创建的 Run，打开详情检查首阶段、快照和审计事件。此处主要负责观测、处理执行队列、审核和阶段推进；不是另一个独立的“新建 Run”入口。
6. 如果 Run 没有出现，先检查 Task 是否创建成功、项目是否已应用 Workflow、Workflow Run 列表过滤器是否清空，再检查 API 日志；不要通过重复创建 Task 来盲目重试。

## 10. 建议的本地验证顺序

1. 登录与会话：确认页面加载、登录、刷新后会话恢复和退出。
2. 项目基础：创建项目、切换项目、查看成员和角色权限。
3. 需求与任务：创建需求、验收标准、任务及任务分配。
4. Workflow：载入内置模板、检查阶段与分支、保存项目 Workflow。
5. 执行中心：创建 Workflow Run，检查阶段轨迹和 Execution 列表。
6. Agent 执行：默认只验证执行计划与队列观测（不是 Dry Run，也不会产生模拟执行结果）；只有配置可信外部 Runtime 后，才启动 Worker 并验证真实协议调用。
7. Artifact：提交交付物，确认人工审核、批准和驳回行为。
8. 返工 Loop：驳回 Artifact，确认生成返工 Execution、回到目标阶段，再次执行和审核。
9. 审计追溯：检查阶段迁移事件、审核记录、返工来源和操作人。

业务规则：Agent 不得自我审批；Worker 回报成功不等于 Artifact 已批准；只读 Orchestrator 决策不会推进阶段；人工验收和最终关闭仍由授权成员完成。

## 11. 常见操作

查看所有服务日志：

```bash
docker compose -f docker-compose.rc8.yaml logs -f
```

停止服务但保留数据库数据：

```bash
docker compose -f docker-compose.rc8.yaml down
```

重新构建并启动：

```bash
docker compose -f docker-compose.rc8.yaml up --build -d
```

**危险操作：** 删除本地数据库卷会清空所有本地测试数据。只有确认不再需要这些数据时才执行：

```bash
docker compose -f docker-compose.rc8.yaml down -v
```

## 12. 故障排查

- `DAEP_ADMIN_TOKEN` / `DAEP_WORKER_TOKEN` / `DAEP_BOOTSTRAP_ADMIN_PASSWORD` 缺失：检查 `.env` 文件是否位于仓库根目录，并确认变量已替换模板占位值。
- Web 登录提示用户名或密码错误：确认首次启动前已设置 `DAEP_BOOTSTRAP_ADMIN_PASSWORD`；用户名为 `admin`。如果数据库卷中已有管理员密码，后续修改 `.env` 不会覆盖已有密码。
- Compose 提示数据库密码缺失：检查 `DAEP_POSTGRES_PASSWORD` 是否已设置。
- API 容器反复重启：查看 `docker compose ... logs daep-api`，优先检查数据库连接、迁移错误和环境变量。
- `/readyz` 返回 503：确认 PostgreSQL 容器 healthy，并检查 API 日志中的连接/迁移异常。
- `/` 返回 503：确认镜像已重新构建，且 `web2.0` 的 Vite build 成功；执行 `docker compose ... up --build -d`。
- 浏览器 API 请求失败：打开开发者工具 Network，检查 API 响应及浏览器控制台，不要仅凭页面空白推断后端故障。
- 端口 8000 被占用：停止占用进程，或调整 Compose 的宿主机端口映射。

## 13. 本地验证边界

- GitLab / TAPD 外部集成暂缓，不作为本地验证阻塞项。
- 外部 Agent Runtime 默认不启用；真实执行必须单独配置和验收。
- 真实浏览器多角色验收、生产备份恢复演练、双成员双 Agent 实机互操作仍属于独立验收门禁。
- CI 全绿代表自动化流水线通过，不替代用户本地浏览器体验和真实环境验收。

## 14. 停止与反馈

本地启动成功后，请保留 `docker compose ps`、`/health`、`/readyz` 的结果；如出现问题，提供对应容器日志和浏览器 Console / Network 错误即可定位。
