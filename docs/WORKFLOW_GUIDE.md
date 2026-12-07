# Workflow 与 Gate 使用说明

## 中文

DAEP Workflow 是项目级任务流转配置。项目 Owner / Manager 或平台管理员可以在「项目治理 → Workflow」中维护流程阶段和允许的流转关系。

### 阶段配置

- 阶段 Key：创建后保持稳定；建议使用大写字母、数字和下划线，例如 `IMPLEMENT`、`INTEGRATION_TEST`。
- 阶段名称：面向团队成员显示的名称。
- 排序：通过上移 / 下移调整展示顺序；排序值保存时由系统连续生成。
- 审批角色：可选无需审批、审核人员、项目管理员或项目 Owner。离开该阶段时由后端校验角色。
- SLA：可设置 5 分钟至 30 天的阶段时限；留空或设置为 0 表示不设时限。
- 流转边：明确配置当前阶段可以进入的后继阶段，可建立分支或回退路径。

### 内置 Workflow 模板

在 Workflow Designer 中选择「模板中心」，目前提供六种可直接载入的内置模板：

- **软件研发流程**：需求待梳理 → 方案设计 → 开发实施 → 集成测试 → 代码与交付评审 → 发布上线 → 完成交付。
- **通用项目管理**：待规划 → 执行中 → 里程碑审核 → 项目验收 → 已完成。
- **审批工作流**：待提交 → 部门审核 → 管理层审批 → 执行中 → 结果复核 → 已归档。
- **Bug 修复流程**：待确认 → 修复中 → 待验证 → 修复验收 → 已解决，验证或验收可退回修复。
- **内容生产流程**：选题策划 → 内容撰写 → 编辑校对 → 内容审核 → 发布上线 → 已发布。
- **AI Agent 自动化**：任务拆解 → Agent 执行 → 结果验证 → 人工审核 → 交付完成，验证和审核可退回执行。

模板中心支持按场景分类、关键词搜索、卡片式流程预览和模板详情查看。每张模板卡片展示阶段数、审批节点数、SLA 配置数与主要阶段路径。\n\n模板预览会展示阶段、审批角色、SLA 和流转边。选择模板只会载入当前编辑器草稿，不会立即写入项目；检查后仍需显式点击「保存 Workflow」。如果当前项目存在状态不属于所选模板的任务，系统会阻止应用，要求先迁移这些任务，避免现有任务状态失去对应阶段。模板均保留 `REVIEW` 和 `DONE`，系统 Gate 与 Quality Policy 不会被模板覆盖。



### 可视化 Workflow 流程画布

Workflow Designer 使用可滚动的 SVG 连线画布呈现阶段拓扑：

- 每个阶段以节点卡片展示 Key、名称、审批角色、SLA 和后继数量。
- 正向流转使用实线箭头；回退或循环流转使用虚线及独立颜色。
- 连线直接依据每个阶段的 `next_keys` 生成，分支和回退不再只依赖文字描述。
- 点击画布节点可直接打开对应阶段编辑器；阶段列表、编辑面板和画布使用同一份 Workflow 草稿。
- 画布不引入独立的持久化坐标，不改变现有 Workflow API 数据结构；节点布局由阶段顺序确定，窄屏可横向滚动。
- REVIEW / DONE、显式流转校验、项目权限、Gate 与 Quality Policy 约束保持不变。

### 自定义 Workflow 模板

自定义模板通过服务端 API 持久化，按租户隔离，不依赖浏览器本地存储：

- `GET /api/v1/workflow-templates`：列出当前成员可见的模板。私有模板仅创建者和平台管理员可见；租户共享模板对同租户成员可见。
- `POST /api/v1/workflow-templates`：创建模板。默认 `PRIVATE`；`TENANT` 共享模板仅平台管理员或全局 Manager 可创建。
- `GET /api/v1/workflow-templates/{id}`、`PUT /api/v1/workflow-templates/{id}`、`DELETE /api/v1/workflow-templates/{id}`：读取、更新和软删除。更新必须提交 `expected_version`，避免覆盖并发修改。
- `GET /api/v1/workflow-templates/{id}/export` 与 `POST /api/v1/workflow-templates/import`：使用带 `format`、`schema_version` 和 `template_version` 的 JSON 包导出/导入。导入后创建为当前用户的私有模板，不接受未知字段或脚本内容。

模板数据仅包含阶段、审批角色、SLA 和显式流转边。服务端强制校验唯一 Stage Key、连续排序、合法流转目标、必需的 `REVIEW` / `DONE` 阶段及 `DONE` 终态；不允许模板携带或覆盖 Gate、Quality Policy 或可执行脚本。模板版本在每次更新时递增，导入格式当前为 schema version 1。删除采用软删除，审计事件记录创建、更新和删除操作。


前端模板中心已接通上述服务端接口：可以保存当前 Workflow 为自定义模板、编辑本人拥有的模板、软删除、导出 JSON 和导入 JSON。模板列表会加载当前成员可见的自定义模板，并与六套内置模板一起搜索、分类和预览。应用自定义模板仍只更新当前 Workflow Designer 草稿，用户检查后再显式保存项目流程。

### 节点配置面板

Workflow Designer 的阶段编辑器现在提供节点配置面板，可配置节点类型、超时、重试策略、Agent Profile Key、Script Registry Key、条件规则、子流程模板引用，以及输入/输出产物声明。条件规则和产物声明以 JSON 数组录入，并由后端 Schema 再次严格校验。

`REVIEW` 仅允许人工或系统节点，`DONE` 固定为系统终态节点。旧阶段在读取时自动采用默认节点类型；旧版自定义模板若未显式填写 `node_config`，导出仍保持原有 Schema v1 阶段字段结构。

面板只保存执行配置引用，不会直接运行 Agent、脚本、条件求值或子流程。执行器必须另行接入受控运行时。
 
### Agent 节点执行记录与审计（Dry Run 阶段）

执行计划现可写入独立的 Workflow Agent 执行记录表，并以独立事件表记录审计轨迹：

- 每条记录绑定租户、项目、任务、Workflow Run、阶段、Profile、发起成员和幂等键。
- 数据库以 `(tenant_id, idempotency_key)` 唯一约束保证重复请求复用同一条执行记录，不重复生成计划事件。
- 状态从 `PLANNED` 进入 `DRY_RUN` 后不可重复转换；事件表只追加计划和 Dry Run 事件。
- 查询必须同时指定租户 ID 与执行记录 ID；PostgreSQL 表启用并强制 RLS。
- 仅保存经过白名单筛选的结果摘要和运行策略，不保存 Token、Prompt 或 Artifact 内容。

当前这一层提供持久化仓储、SQLite 启动建表和 PostgreSQL Alembic 迁移（0053）。**尚未开放 HTTP 执行/查询 API，也未接入真实 Agent 调度**；Dry Run 仍不触发外部执行。执行查询 API、完整审计状态机和 Artifact 引用绑定将在后续阶段接入。

### Agent 节点受控执行基础（当前为 Dry Run）

Agent 节点运行时第一阶段提供服务端受控 Profile Registry、执行计划校验和 Dry Run：

- Profile Key 必须存在于服务端注册表，且 Profile 必须启用；节点配置不能自行注册 Profile 或提供执行代码、Token、凭据。
- 执行计划要求由 Member 发起，任务处于 `READY` 或 `IN_PROGRESS`，并且 Agent 对该任务的分配状态为 `ACCEPTED`。
- Profile 可限制租户和项目范围；租户或项目不匹配时拒绝生成执行计划。
- 执行计划生成稳定幂等键，绑定租户、项目、任务、Workflow Run、阶段和 Profile，供后续真实执行器去重。
- Dry Run 只返回经过校验的执行计划元数据，不调用 Agent、不读取凭据、不写入任务或 Artifact，也不产生外部副作用。

本阶段**没有启用真实 Agent 调度**。当前 Registry 由可信服务端代码显式注入，尚未提供面向用户的 Profile 管理 API；执行审计持久化、运行记录、Artifact 输入输出绑定、超时取消和幂等重试执行器将在接入真实运行时前继续实现。不能将 Dry Run 状态视为任务已执行或已完成。

### 节点类型与执行配置（Schema 阶段）

Workflow 节点配置使用版本化、严格字段校验的声明式 Schema。当前定义以下节点类型：

- `MANUAL`：人工执行；兼容所有未声明节点类型的旧阶段。
- `AGENT`：引用服务端登记的 Agent Profile Key，不在 Workflow 配置中保存凭据或运行时密钥。
- `SCRIPT`：引用受控 Script Registry Key；不接受内联脚本、Shell 命令或任意代码。
- `CONDITION`：使用字段路径、比较运算符和值组成的声明式规则，不使用 `eval` 或动态表达式。
- `SUBWORKFLOW`：引用 Workflow 模板 ID，配置的最大嵌套深度限制为 5。
- `SYSTEM`：系统治理节点；`DONE` 固定为终态系统节点，`REVIEW` 仅允许人工或系统节点。

每个节点可声明输入和输出产物（名称、产物类型、是否必需及说明），并包含有界的超时、重试次数和重试间隔配置。Schema 版本当前为 1，未知字段会被拒绝。

**当前边界：** 本阶段只建立并测试配置 Schema，不代表 Agent 调度、脚本运行、条件求值或子流程执行器已经启用。上述运行能力必须在后续阶段接入受控运行时，并补齐租户隔离、权限校验、审计、超时和资源限制后才能投入使用。旧配置缺少节点类型时按 `MANUAL` 解释，不要求立即迁移已有项目。
 
### 系统治理约束

- `REVIEW` 审核阶段必须保留。
- `DONE` 完成阶段必须保留，并作为终态。
- 系统强制 Gate（`REVIEW_REQUIRED`、`DELIVERY_EVIDENCE`）不可在项目配置中关闭或削弱。
- 交付质量策略由独立的 Quality Policy 管理，不应通过普通 Gate 绕过。
- 删除阶段前，界面会检查已加载的项目任务；仍有任务处于该阶段时必须先迁移任务。
- 阶段 Key 不允许通过编辑器重命名，以免使已有任务状态失去映射。

### 任务运行时

任务详情会展示当前阶段、阶段 SLA 和允许的下一步。界面只展示配置图中明确允许的流转目标；最终权限、Gate、交付证据和质量策略仍由服务端执行。每次流转都会写入 `task.workflow.transitioned` 事件，配置变更写入 `project.workflow.updated` 事件。

旧任务的 `READY` 状态继续兼容已有以 `OPEN` 为首阶段的流程配置。

### SLA 当前边界

当前版本保存并展示 SLA 时限，但尚未实现自动超时升级、超时通知或后台 SLA 扫描。SLA 目前是流程配置和人工跟踪依据，不应视为自动告警或强制阻断机制。

## English

DAEP Workflow is a project-scoped task transition graph. Project Owners / Managers and platform administrators can configure it under **Project Governance → Workflow**.

### Stage configuration

- **Key:** immutable after creation; use stable uppercase identifiers such as `IMPLEMENT` or `INTEGRATION_TEST`.
- **Name:** human-readable stage label.
- **Order:** reorder stages with the move-up / move-down controls; contiguous order values are generated on save.
- **Approval role:** none, reviewer, manager, or owner. The backend checks the required role when leaving a stage.
- **SLA:** configure a duration from 5 minutes to 30 days. Empty or zero means no SLA.
- **Transitions:** explicitly define outgoing edges, including branches and rework paths.

### Governance constraints

- The `REVIEW` stage is mandatory.
- The `DONE` stage is mandatory and terminal.
- System gates (`REVIEW_REQUIRED`, `DELIVERY_EVIDENCE`) cannot be disabled or weakened by project configuration.
- Artifact quality rules remain managed by the separate Quality Policy.
- The UI prevents deleting a stage while a loaded project task is still in that status.
- Stage keys cannot be renamed in the editor, preserving compatibility with existing task statuses.

### Runtime behavior

Task details show the current stage, configured SLA, and permitted next stages. The UI only offers transitions explicitly present in the graph. Authorization, gates, evidence requirements, and quality checks are enforced by the backend. Transitions emit `task.workflow.transitioned`; configuration changes emit `project.workflow.updated`.

Legacy tasks in `READY` remain compatible with configurations whose initial stage is `OPEN`.

### Current SLA limitation

This release stores and displays SLA durations, but does not yet run automatic breach detection, escalation, notifications, or a background SLA scanner. SLA is currently configuration and manual tracking metadata, not an automatic alert or blocking mechanism.
