# 需求分析、人工评审与正式需求创建

## 业务职责

- Agent 根据原始需求形成结构化分析结果，并使用 Agent 身份向项目提交分析记录。
- 人类平台管理员或项目 Reviewer / Owner / Manager 负责最终审核；工作职责仅描述身份，普通 Member 即使为产品也不可审核。Agent 不能批准、驳回或创建正式需求。
- Human 审核通过时，System 在同一数据库事务内创建正式 Requirement，并写入分析版本、审核记录和来源关联。
- Agent 不会在审核通过后再次被调用；正式需求直接使用已审核的分析快照。

## 从网页录入原始需求

项目成员可在「项目 → 需求分析与评审」录入标题、问题和期望结果、可选来源链接。原始记录先处于「待分析」，不会变成正式需求，也不会自动启动运行时。具有项目治理权限的成员（项目 Owner/Manager 或平台管理员）手动指派给当前有有效项目绑定的 Agent。指派不代表 Agent 在线；约定的本地 Agent 用自己的身份主动读取并接取该项目中指派给它的原始需求。

领取期限为 30 分钟。失败可由该 Agent 报告并释放回待分析；过期或绑定失效可由项目管理方重新指派，不会后台循环重试。领取凭据只用于提交这一条原始需求的初次结构化分析。重复提交相同结果返回同一分析记录。后续退回修改仍使用原有版本机制，批准之前不会创建正式需求。

「工作与看板 → 新建正式需求」为现有明确直建路径，使用原有角色与接口。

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

发布版 Workflow 的运行完成与任务交付分开。最后一步成功会将 Run 标为完成并记审计；已经完成的发布 Run 也可在执行中心显示「运行已完成，任务待交付」。现有有权限的任务审核者使用同一 Run 的「确认任务交付」，系统检查已审批的当前运行任务制品、质量策略、未关闭风险、工作包及门禁。通过后原任务置为 DONE、进度 100%，活跃任务授权结束为 COMPLETED，保留一条任务收尾审计。重试不重复写入，不创建传统 Run，也不自动更改历史任务。证据不足时在原任务补齐并审核后再确认。

## Agent Runtime 与 Worker 执行边界

- Worker 可领取已计划的 Agent Execution，获取当前有效租约对应的只读任务上下文，并在执行期间续租。
- 配置外部 Runtime URL 与独立 Runtime Token 后，Worker 才启用 Runtime 调用；未配置时执行轮询关闭。
- Runtime 返回的终态结果与 Artifact 元数据通过当前有效 Worker 租约回传。DAEP 不把 Worker 租约或成功回报解释为外部 Runtime 进程健康，也不把执行成功解释为业务验收完成。
- Artifact 必须逐项由有权限的成员审核。当前有效执行的 Artifact 未全部批准时，Orchestrator 不允许据此推进阶段；被新执行替代的历史执行不继续阻塞当前阶段。
- Worker drain 仅停止领取新执行；活跃租约必须允许完成。租约过期后的恢复需要人工确认外部 Runtime 已停止，不能仅凭 Worker 离线推断 Runtime 已退出。
- 当前 Runtime context 是受限只读快照；仓库、任意文件、外部凭据和更广泛工程上下文并非默认开放能力。

## 质量分析与追溯

质量分析 API 提供 7/30/90 天窗口的 Workflow、阶段、Agent Profile、Worker、Artifact 审核及每日趋势统计，并提供执行记录和 Artifact 审核记录的独立分页追溯。执行记录与审核记录均支持按已加载数据导出 CSV；导出不改变执行状态或审核结果。质量分析为只读能力，不触发重试、审批或阶段推进。


## 运行记录

新建任务时，系统即创建 Workflow Run，并按项目 Workflow 配置记录初始阶段快照；任务每次成功执行阶段流转时，系统更新 Run 当前阶段并追加不可变事件。历史任务若在功能启用前没有 Run，则在首次观察到阶段流转时建立基线，不伪造之前的历史。记录包含 tenant、project、task、Workflow 配置快照、当前阶段、操作者类型、阶段流转意见和时间戳。回退流转按普通阶段事件保留，因此可以追踪 TEST → IMPLEMENT 等返工路径。

## API

- `GET /api/v1/projects/{project_id}/workflow-runs/summary`：执行实例总览、阶段分布和未建立 Run 的任务数量。
- `GET /api/v1/projects/{project_id}/workflow-runs`：按状态和阶段筛选执行实例，支持分页。
- `GET /api/v1/projects/{project_id}/workflow-runs/{run_id}`：Workflow 快照和完整阶段事件时间线。

当前历史数据不会被伪造补录。新任务从创建时开始记录完整 Run；功能上线前已存在的任务会在首次阶段流转时建立追踪基线，之前的变化仍保留在原审计事件中，但不宣称具备完整阶段时间线；执行中心会将未建立 Run 的任务单独统计。Agent 节点执行记录与 Workflow Run 是不同实体。Worker 已支持可选外部 Agent Runtime HTTP 适配（由部署环境配置 Runtime URL 和独立 Token），但这不表示 DAEP 托管 Runtime，也不表示当前部署已经连接真实 Runtime。


## Workflow Orchestrator 决策核心（RC73）

- `GET /api/v1/projects/{project_id}/workflow-runs/{run_id}/orchestration` 返回当前 Run 的下一步决策，不执行外部运行时，也不修改 Task 或 Run 状态。
- AGENT 节点必须有当前阶段的有效执行；Worker 成功且所有交付物经人工 APPROVED 后，才会被判定为可评估下一阶段。
- PENDING 交付物返回等待人工验收；REJECTED 交付物返回返工要求；已被新执行替代的历史 Execution 不参与当前阶段阻塞判断。
- MANUAL 节点始终要求人工动作。多条 next_keys 必须经过分支条件评估，不能擅自选择第一条路径。
- SCRIPT / SUBWORKFLOW 节点在相应可信运行时适配器接入前明确报告未配置；CONDITION 节点在获得受限条件上下文前不会猜测结果。
- 决策输出会区分下一节点是 AGENT、MANUAL、SYSTEM、SCRIPT、CONDITION 或 SUBWORKFLOW，并返回建议动作和阻塞原因。
- 此版本是 Orchestrator 的确定性决策核心与只读 API。它不会伪装成已完成的自动调度：Agent 真实调用、脚本执行、分支上下文求值和受治理的阶段状态变更仍需各自的执行适配器与事务边界。
