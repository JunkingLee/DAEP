# DAEP 1.1.0 Runtime Compatibility Matrix

## 目标

Phase 1 的原则是：不重建已有 Workflow Runtime，而是在现有 Run / Execution / Artifact 能力之上建立独立的 Step Instance、Gate Instance、Decision Record，并让旧 API 逐步改为调用 Runtime 语义。

1.1.0 不接入企业外部工具；TAPD、GitLab、CI/CD 保持后续版本范围。

## 1. 现有对象与 1.1.0 目标对象

| 现有对象 | 当前职责 | 1.1.0 处理 | 权威性 |
|---|---|---|---|
| workflow_runs | Run 生命周期、当前阶段投影、Snapshot | 保留；增加与 Step Instance 的运行时关系 | Run 权威 |
| workflow_run_events | 审计历史 | 保留；Step/Gate/Decision 产生事件 | 审计历史 |
| workflow_agent_executions | Agent 执行、Lease、Retry、Worker Result | 原样复用 | Execution 权威 |
| workflow_agent_execution_artifacts | Agent 正式产物 | 原表继续作为 Artifact 聚合入口；新增 Revision/Review 运行时记录 | Artifact 元数据权威 |
| project_gates | Gate Definition 配置 | 继续作为配置；禁止直接当 Runtime Gate | Definition 权威 |
| workflow_orchestrator.py | 根据 Snapshot + Execution 做下一步决策 | 保留安全决策函数；Phase 2 改为消费 Step Instance/Gate Instance | 决策器 |
| workflow_run_store.py | Run 启动、阶段迁移、历史事件 | 保留兼容入口；新 Runtime Service 成为 Step/Gate 状态写入入口 | Run 写入入口 |
| workflow_agent_execution_store.py | Agent Execution/Lease/Result | 保留，不创建第二套 Execution | Execution 写入入口 |

## 2. API 兼容策略

### 可以继续保持的 API

- Workflow Template/Version 配置 API：继续管理 Definition。
- Workflow Run 创建/查询 API：继续管理 Run。
- Agent Execution API：继续管理 Execution、Lease、Retry、Worker Result。
- Artifact 提交 API：继续提交 Artifact 元数据。
- Artifact Review API：保留现有字段作为兼容投影。

### 必须逐步迁移到 Runtime Service 的 API

- 当前以 current_stage_key 直接推进流程的 API。
- 当前直接写 workflow_run_events 来表达状态变化的 API。
- 当前直接通过 project_gates 判断运行时是否等待审批的 API。
- 当前通过事件或阶段名称推断是否完成的 API。

迁移后的原则：

API → Runtime Service → Step Instance / Gate Instance / Decision Record → 现有 Execution/Artifact Store

而不是：

API → 修改 current_stage_key → 写事件 → 猜下一步

## 3. 查询迁移

### 第一优先级

以下查询必须从阶段投影迁移到 Step Instance：

- 当前正在执行哪个 Step
- 某个 Step 的 attempt / rework lineage
- Step 是否完成
- Step 是否被拒绝或失败
- 当前 Run 的执行路径

workflow_runs.current_stage_key 仅保留为兼容/展示投影，不再作为 Step Instance 身份。

### 第二优先级

以下查询必须从 Definition 迁移到 Gate Instance：

- 当前是否存在 WAITING Gate
- 谁可以做当前 Gate Decision
- Gate 是否已解决
- Gate Decision 的幂等记录
- Gate 的 approver snapshot

project_gates 只表示配置，不表示某一次运行中的 Gate。

## 4. 状态边界

### Execution Retry

同一个 Step 的 Agent 执行层重试。
- 复用 workflow_agent_executions
- 复用 Worker Lease / Retry
- 不创建新的 Workflow Step Instance

### Workflow Rework

业务步骤被拒绝后重新执行。
- 创建新的 Step Instance
- rework_of_step_instance_id 指向原 Step Instance
- 新 Artifact Revision
- 新 Agent Review / Decision
- 保留原 Step/Artifact/Review 历史

### Run Restart

整个 Workflow Run 的重新启动。
- 复用现有 parent_run_id / restart lineage
- 不把 Run Restart 当成 Step Rework

## 5. DB 兼容原则

第一批 Runtime Migration 只新增以下运行时事实：

1. workflow_step_instances
2. workflow_gate_instances
3. workflow_gate_decisions
4. workflow_artifact_revisions
5. workflow_agent_artifact_reviews

不复制：
- Agent Execution
- Worker Lease
- Retry
- Workflow Run
- Artifact 元数据

所有新表均遵循 PostgreSQL 17 + Alembic + tenant RLS。

## 6. 固定 SDLC 规则清理

app/workflow_node_schema.py 中把 DONE 强制成 SYSTEM、REVIEW 限制为 MANUAL/SYSTEM 的规则与 1.1.0 原则冲突。

1.1.0 中：
- DONE、REVIEW 只是用户定义的 key。
- Node type 由用户 Workflow Definition 决定。
- 终止行为由显式 Definition 语义决定，而不是 key 名称决定。
- Runtime 不根据阶段名称推断业务角色。

## 7. 第一阶段验收链

Workflow Version → Workflow Run → Step Instance → Agent Execution → Artifact → Artifact Revision → Agent Review → Step Completed → Human Step → Gate Instance WAITING → Decision Record APPROVED → Next Step

拒绝路径：

Gate/Review REJECTED → configured rework target → new Step Instance → new Artifact Revision → new Review → old history immutable

## 8. 本阶段明确不做

- TAPD / GitLab / CI/CD Connector
- 外部工具同步
- 通用文件存储
- ANY / ALL / QUORUM 等复杂审批模式
- 固定 SDLC 阶段审批规则
- 第二套 Agent Execution Runtime