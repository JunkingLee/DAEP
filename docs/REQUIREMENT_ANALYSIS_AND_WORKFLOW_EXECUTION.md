# 需求分析、人工评审与正式需求创建

## 业务职责

- Agent 根据原始需求形成结构化分析结果，并使用 Agent 身份向项目提交分析记录。
- Human Reviewer / Owner / Manager 或产品职能成员负责最终审核；Agent 不能批准、驳回或创建正式需求。
- Human 审核通过时，System 在同一数据库事务内创建正式 Requirement，并写入分析版本、审核记录和来源关联。
- Agent 不会在审核通过后再次被调用；正式需求直接使用已审核的分析快照。

## API

- `POST /api/v1/projects/{project_id}/requirement-analyses`：提交分析结果。Agent 必须具有 ACTIVE 项目绑定；Human 提交也必须是项目成员。
- `GET /api/v1/projects/{project_id}/requirement-analyses`：分页查询项目分析记录。
- `GET /api/v1/projects/{project_id}/requirement-analyses/{analysis_id}`：分析详情及审核历史。
- `POST /api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review`：Human 审核，decision 为 APPROVE、REJECT 或 CHANGES_REQUESTED。

Agent MCP Adapter 提供 `submit_requirement_analysis` 工具，Agent 可将结构化分析直接提交到其已绑定的项目；工具不提供审核或正式需求创建权限。\n\nAPPROVE 会原子地创建 Requirement、保存 review 和 source link；同一 analysis 只能创建一个 Requirement。创建失败时整个事务回滚，可在修复后重新审核。已 APPROVE/REJECT 的最终状态不可重复决策；CHANGES_REQUESTED 后可由 Agent 提交新版本的分析记录（当前版本以新记录重新提交，避免覆盖已审核快照）。

## 数据与安全

- 分析、审核、来源关联均按 tenant_id 和 project_id 隔离。
- 审核记录绑定不可变的 analysis_version。
- 来源关联表对 analysis_id 和 requirement_id 均有唯一约束，避免重复创建。
- Agent 只允许通过其 ACTIVE 项目绑定提交分析，不继承其所有者的审核权限。
- 生产 PostgreSQL 通过迁移 0054 建表并启用 FORCE RLS；SQLite 在应用启动时初始化表结构。

# Workflow 执行中心

## 运行记录

新建任务时，系统即创建 Workflow Run，并按项目 Workflow 配置记录初始阶段快照；任务每次成功执行阶段流转时，系统更新 Run 当前阶段并追加不可变事件。历史任务若在功能启用前没有 Run，则在首次观察到阶段流转时建立基线，不伪造之前的历史。记录包含 tenant、project、task、Workflow 配置快照、当前阶段、操作者类型、阶段流转意见和时间戳。回退流转按普通阶段事件保留，因此可以追踪 TEST → IMPLEMENT 等返工路径。

## API

- `GET /api/v1/projects/{project_id}/workflow-runs/summary`：执行实例总览、阶段分布和未建立 Run 的任务数量。
- `GET /api/v1/projects/{project_id}/workflow-runs`：按状态和阶段筛选执行实例，支持分页。
- `GET /api/v1/projects/{project_id}/workflow-runs/{run_id}`：Workflow 快照和完整阶段事件时间线。

当前历史数据不会被伪造补录。新任务从创建时开始记录完整 Run；功能上线前已存在的任务会在首次阶段流转时建立追踪基线，之前的变化仍保留在原审计事件中，但不宣称具备完整阶段时间线；执行中心会将未建立 Run 的任务单独统计。Agent 节点执行记录与 Workflow Run 是不同实体；现有 Agent Runtime 仍为 Dry Run，不代表真实 Agent 调度。
