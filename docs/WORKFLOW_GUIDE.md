# Workflow 与 Gate 使用说明

## 中文

DAEP Workflow 是项目级任务流转配置。项目 Owner / Manager 或平台管理员可以在「项目治理 → Workflow」中维护流程阶段和允许的流转关系。

### 阶段配置

- 阶段 Key：创建后保持稳定；建议使用大写字母、数字和下划线，例如 `IMPLEMENT`、`INTEGRATION_TEST`。
- 阶段名称：面向团队成员显示的名称。
- 排序：通过上移 / 下移调整展示顺序；排序值保存时由系统连续生成。
- 审批方式：可配置为无需人工审批、指定项目成员或项目角色（Reviewer / Manager / Owner）。指定成员必须是当前项目成员；指定角色必须在当前项目至少有一名成员。Workflow 模板不绑定具体审批人，项目应用模板后再选择。离开该阶段时按 Workflow 配置的审批目标执行。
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

- 每个阶段以节点卡片展示 Key、名称、审批目标、SLA 和后继数量。
- 正向流转使用实线箭头；回退或循环流转使用虚线及独立颜色。
- 连线直接依据每个阶段的 `next_keys` 生成，分支和回退不再只依赖文字描述。
- 点击画布节点可直接打开对应阶段编辑器；阶段列表、编辑面板和画布使用同一份 Workflow 草稿。
- 画布不引入独立的持久化坐标，不改变现有 Workflow API 数据结构；节点布局由阶段顺序确定，窄屏可横向滚动。
- REVIEW / DONE、显式流转校验、项目权限、Gate 与 Quality Policy 约束保持不变。

### 1.2.0 UX-07 编排器：画布与节点属性

- 从项目治理进入工作流编排器。左侧画布与列表排序视图共用一份当前项目草稿；右侧「基础」显示谁执行、怎样完成、完成后去哪；「流转与验收」维护普通出口、产物驳回返工及执行后门禁；「高级」维护运行参数和低频兼容信息。
- 人工执行人及门禁审批人支持选择多个当前项目成员；Agent 请选择实际获准接入项目的 Agent，填写 Profile Key。项目成员工作职责是身份说明，不决定执行候选或审核权限。Profile Key 已填写不代表运行环境已注册、已连接或已有任务 Grant。
- 实际发布版支持人工、Agent、系统三类节点。人工完成由指定成员办理；Agent 执行成功后仍须正式产物审核；系统节点需要执行对应系统步骤。脚本、条件和子流程仍保留在兼容配置中，但当前不能发布运行。
- 普通推进目标（`next_keys`）与 Agent 产物审核驳回（`reject_target_key`）分开；Agent 允许同节点返工。发布版执行后审批门禁使用独立具名审批人及通过、驳回目标，门禁启用后执行完成先进入门禁，不能将其当作普通出口。传统阶段审批（`approval_role` / `approval_member_id`）独立折叠，不合并至发布版门禁。普通出口为空的发布版节点执行完成可结束 Run；保存传统流程时服务端可能按阶段顺序补齐空出口。
- 「检查配置」检查发布所需的基本配置，并选中对应节点与属性页签，最终以服务端校验为准，不执行任何写操作。流程结束不等于正式任务交付，更不等于独立需求 QA 验收。
- 「保存并应用工作流」仍是 `PUT /api/v1/projects/{pid}/workflow`，修改传统项目流程，受 REVIEW 阶段等原有校验约束。「发布版本」仍是 `POST /api/v1/projects/{pid}/workflow-versions`，新增或复用内容一致的不可变版本，供新任务选择，不应用到当前传统流程、不修改已有 Run。加载历史版本只复制到草稿。
- 当前接口未持久化顶层画布位置、节点备注、责任职能、旧证据标签（position / description / owner_function / required_evidence），因此这些字段仅用于本次草稿辅助，不作为已生效或已核验的完成条件。既有 `node_config` 声明保持，不把草稿标签自动变成 outputs 或新增审核规则。如需持久化上述字段或增加真正准出证据编辑，需要另行设计服务端契约。
- 草稿只属于打开时的账户与项目。切换项目/账户或丧失配置权限时关闭并清除旧草稿；正常关闭、替换草稿会就未保存修改确认。请求成功与刷新失败分开提示，不自动重试写入。已关闭项目可查看配置和已发布版本，所有编辑和提交保持禁用。
- 验证：`web2.0/tests/workflow-canvas.contract.mjs` 覆盖画布边和交互；`tests/test_workflow_designer_save_e2e.py` 使用实际 API 和 Chromium 覆盖旧具名审批保存、发布版门禁、必填定位、只读项目及跨项目迟到响应。实际交付还需要完整 CI 和公司环境验证。

### 自定义 Workflow 模板

自定义模板通过服务端 API 持久化，按租户隔离，不依赖浏览器本地存储：

- `GET /api/v1/workflow-templates`：列出当前成员可见的模板。私有模板仅创建者和平台管理员可见；租户共享模板对同租户成员可见。
- `POST /api/v1/workflow-templates`：创建模板。默认 `PRIVATE`；`TENANT` 共享模板仅平台管理员或全局 Manager 可创建。
- `GET /api/v1/workflow-templates/{id}`、`PUT /api/v1/workflow-templates/{id}`、`DELETE /api/v1/workflow-templates/{id}`：读取、更新和软删除。更新必须提交 `expected_version`，避免覆盖并发修改。
- `GET /api/v1/workflow-templates/{id}/export` 与 `POST /api/v1/workflow-templates/import`：使用带 `format`、`schema_version` 和 `template_version` 的 JSON 包导出/导入。导入后创建为当前用户的私有模板，不接受未知字段或脚本内容。

模板数据仅包含阶段、审批角色、SLA 和显式流转边；具体项目审批人不随模板绑定。服务端强制校验唯一 Stage Key、连续排序、合法流转目标、必需的 `REVIEW` / `DONE` 阶段及 `DONE` 终态；不允许模板携带或覆盖 Gate、Quality Policy 或可执行脚本。模板版本在每次更新时递增，导入格式当前为 schema version 1。删除采用软删除，审计事件记录创建、更新和删除操作。


前端模板中心已接通上述服务端接口：可以保存当前 Workflow 为自定义模板、编辑本人拥有的模板、软删除、导出 JSON 和导入 JSON。模板列表会加载当前成员可见的自定义模板，并与六套内置模板一起搜索、分类和预览。应用自定义模板仍只更新当前 Workflow Designer 草稿，用户检查后再显式保存项目流程。

### 节点配置面板

Workflow Designer 的阶段编辑器现在提供节点配置面板，可配置节点类型、超时、重试策略、Agent Profile Key、Script Registry Key、条件规则、子流程模板引用，以及输入/输出产物声明。条件规则和产物声明以 JSON 数组录入，并由后端 Schema 再次严格校验。

`REVIEW` 仅允许人工或系统节点，`DONE` 固定为系统终态节点。旧阶段在读取时自动采用默认节点类型；旧版自定义模板若未显式填写 `node_config`，导出仍保持原有 Schema v1 阶段字段结构。

面板只保存执行配置引用，不会直接运行 Agent、脚本、条件求值或子流程。执行器必须另行接入受控运行时。
 
### Agent 节点执行记录与审计

执行计划现可写入独立的 Workflow Agent 执行记录表，并以独立事件表记录审计轨迹：

- 每条记录绑定租户、项目、任务、Workflow Run、阶段、Profile、发起成员和幂等键。
- 数据库以 `(tenant_id, idempotency_key)` 唯一约束保证重复请求复用同一条执行记录，不重复生成计划事件。
- 状态从 `PLANNED` 进入 `DRY_RUN` 后不可重复转换；事件表只追加计划和 Dry Run 事件。
- 查询必须同时指定租户 ID 与执行记录 ID；PostgreSQL 表启用并强制 RLS。
- 仅保存经过白名单筛选的结果摘要和运行策略，不保存 Token、Prompt 或 Artifact 内容。

当前已提供执行记录、执行事件、Worker 事件、Artifact 记录及对应的成员查询 API。执行中心还提供队列、Worker、审计、异常告警、租约恢复、质量分析和追溯接口。数据库结构统一由 PostgreSQL 17 + Alembic 迁移维护。执行记录与 Workflow Run 分离：前者描述一次 Agent 执行尝试，后者描述任务的阶段生命周期。

### Agent 节点受控执行与外部 Runtime 适配

Agent 节点运行时第一阶段提供服务端受控 Profile Registry、执行计划校验和 Dry Run：

- Profile Key 必须存在于服务端注册表，且 Profile 必须启用；节点配置不能自行注册 Profile 或提供执行代码、Token、凭据。
- 执行计划要求由 Member 发起，任务处于 `READY` 或 `IN_PROGRESS`，并且 Agent 对该任务的分配状态为 `ACCEPTED`。
- Profile 可限制租户和项目范围；租户或项目不匹配时拒绝生成执行计划。
- 执行计划生成稳定幂等键，绑定租户、项目、任务、Workflow Run、阶段和 Profile，供后续真实执行器去重。
- Dry Run 只返回经过校验的执行计划元数据，不调用 Agent、不读取凭据、不写入任务或 Artifact，也不产生外部副作用。

当前 Worker 已具备可选的外部 Agent Runtime HTTP 适配能力：配置 `DAEP_AGENT_RUNTIME_URL` 和独立的 `DAEP_AGENT_RUNTIME_TOKEN` 后，Worker 可领取执行、获取租约范围内的任务上下文、调用外部 Runtime、续租并回传执行结果及 Artifact 元数据。未配置 Runtime URL 时，Agent 执行轮询保持关闭。该适配器不代表 DAEP 托管或启动 Agent Runtime；Runtime 仍由外部环境负责运行和管理。

当前仍有明确边界：Agent Profile Registry 由可信服务端注入，尚无完整的面向用户 Profile 管理界面/API；Runtime 请求上下文目前是受限只读快照，不代表任意文件、仓库或凭据已自动开放；Worker 回报成功仅代表执行结果已回传，Task/Workflow 不会因此自动完成。Artifact 元数据进入独立人工审核流程，只有当前执行的有效 Artifact 全部获得人工批准，才具备继续推进的条件。生产接入仍需针对实际 Runtime 完成配置、身份授权、网络、超时、故障恢复和端到端验收。

### 节点类型与执行配置（Schema 阶段）

Workflow 节点配置使用版本化、严格字段校验的声明式 Schema。当前定义以下节点类型：

- `MANUAL`：人工执行；兼容所有未声明节点类型的旧阶段。
- `AGENT`：引用服务端登记的 Agent Profile Key，不在 Workflow 配置中保存凭据或运行时密钥。
- `SCRIPT`：引用受控 Script Registry Key；不接受内联脚本、Shell 命令或任意代码。
- `CONDITION`：使用字段路径、比较运算符和值组成的声明式规则，不使用 `eval` 或动态表达式。
- `SUBWORKFLOW`：引用 Workflow 模板 ID，配置的最大嵌套深度限制为 5。
- `SYSTEM`：系统治理节点；`DONE` 固定为终态系统节点，`REVIEW` 仅允许人工或系统节点。

每个节点可声明输入和输出产物（名称、产物类型、是否必需及说明），并包含有界的超时、重试次数和重试间隔配置。Schema 版本当前为 1，未知字段会被拒绝。

**当前边界：** `AGENT` 已具备 Worker 到外部 Runtime 的可选执行适配，但真实 Runtime 是否可用取决于部署配置和外部服务状态；`SCRIPT`、`CONDITION`、`SUBWORKFLOW` 仍只有声明式配置与 Orchestrator 阻塞判断，尚未形成可投入生产的完整执行器。旧配置缺少节点类型时按 `MANUAL` 解释，不要求立即迁移已有项目。
 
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

Workflow 阶段 SLA 已保存并展示，执行中心也提供阶段耗时与超时观测；但这不等同于完整的阶段 SLA 自动治理。阶段级后台扫描、自动升级、通知策略及超时后的强制阻断/恢复闭环仍需单独实现。执行队列中的租约过期、执行超时和心跳陈旧告警属于 Worker/Execution 运行告警，不应与 Workflow 阶段 SLA 混为一谈。

## English

DAEP Workflow is a project-scoped task transition graph. Project Owners / Managers and platform administrators can configure it under **Project Governance → Workflow**.

### Stage configuration

- **Key:** immutable after creation; use stable uppercase identifiers such as `IMPLEMENT` or `INTEGRATION_TEST`.
- **Name:** human-readable stage label.
- **Order:** reorder stages with the move-up / move-down controls; contiguous order values are generated on save.
- **Approval target:** none, a specific project member, or a project role (reviewer, manager, owner). A specific approver must be a current project member; a role target must have at least one current project member. Templates do not bind a specific person.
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

Workflow stage SLA durations are stored and displayed, and stage-duration observability is available. A complete stage-level SLA governance loop (background scanning, escalation, notification policy, and enforced blocking/recovery) is still pending. Worker lease-expiry, execution-timeout, and stale-heartbeat alerts are execution-runtime alerts, not Workflow stage SLA enforcement.
