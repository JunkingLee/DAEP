# DAEP 1.1.0 Runtime Domain Model：字段与状态矩阵

> 基于 develop/1.1.0 当前实现盘点。本文先锁定领域边界与复用策略，不直接创建新表。
> 原则：复用现有 Runtime 数据，逐步收敛为统一模型；不建立第二套 Workflow Runtime。

## 1. Domain Matrix

| Domain | 当前载体 | 1.1.0 定位 | 动作 |
|---|---|---|---|
| Workflow Definition | workflow_templates + snapshot payload | 用户定义的 Workflow | 扩展/统一 |
| Workflow Version | template_version + run snapshot | 可发布、不可变的执行基线 | 明确实体语义 |
| Workflow Run | workflow_runs | 一次 Workflow 执行实例 | 复用并扩展 |
| Run Event | workflow_run_events | 不可变运行审计 | 复用 |
| Step Definition | snapshot stage item | Workflow Version 中的步骤定义 | 复用 snapshot 定义 |
| Step Instance | 当前由 current_stage_key + events 隐式表达 | 一次 Step 的运行实例 | 新增运行时实体 |
| Execution | workflow_agent_executions | Step 的具体执行 | 扩展为 Actor Execution 语义 |
| Human Execution | MANUAL node + API/event | Human Step 的实际执行 | 补充统一语义 |
| System Execution | SYSTEM node | 系统执行记录 | 统一语义 |
| Artifact | workflow_agent_execution_artifacts | Agent 正式产物 | 复用并扩展 |
| Artifact Revision | 当前 artifact_key + execution 关系 | 返工产生的新版本 | 新增/扩展 |
| Agent Review | artifact review 字段 | Agent 正式产物的人工审核责任 | 从字段升级为运行时记录 |
| Gate Definition | project_gates / Workflow config | 用户 Workflow 中的 Gate 定义 | 复用配置语义 |
| Gate Instance | 无 | 某次 Run 中的 Gate 生命周期 | 新增 |
| Decision Record | run event / gate config | Gate 的不可变决定 | 新增 |
| Rework | restart/intervention/execution retry | Workflow 配置的重新执行路径 | 统一 Runtime 语义 |

## 2. Workflow Run

现有字段基本继续保留：

id, tenant_id, project_id, task_id, status, current_stage_key, workflow_snapshot_json, workflow_snapshot_sha256, started_at, updated_at, completed_at, parent_run_id, restart_idempotency_key, restart_reason。

1.1.0 需要明确：
- workflow_snapshot_json 是 Run 创建时绑定的 Version Snapshot；
- workflow_snapshot_sha256 是完整性校验，不是 Version 身份；
- current_stage_key 只能作为当前投影，不能承担 Step Instance 身份；
- restart lineage 属于 Run 层，不代替 Workflow Rework；
- Run 状态与 Step/Gate 状态分层。

当前 Run 状态继续为：
ACTIVE -> COMPLETED / CANCELLED。

## 3. Step Instance

当前缺少独立 Step Instance。

建议最小语义：

- id
- tenant_id
- workflow_run_id
- step_key
- step_definition_snapshot
- status
- attempt_no
- rework_of_step_instance_id
- started_at
- updated_at
- completed_at

候选状态：

PENDING -> READY -> RUNNING -> COMPLETED / REJECTED / FAILED / CANCELLED

具体状态机在 Phase 2 最终冻结；Phase 1 只冻结领域边界。

## 4. Execution

现有 Agent Execution 已包含 idempotency、retry、worker outcome、lease、worker result、intervention 等能力，因此不应重新建立 Agent Execution 表。

1.1.0 将其概念提升为：

Step Instance
  -> Execution
     -> actor_type = AGENT
     -> actor_type = HUMAN
     -> actor_type = SYSTEM

实际数据库是否改变现有表名，需要先检查所有调用方。

Agent Worker 的 lease/retry/heartbeat 属于 Execution Infrastructure，而不是 Workflow Definition。

## 5. Artifact

现有 Artifact 已保存 execution_id、project_id、task_id、artifact_key、artifact_type、title、uri、commit_sha、metadata、created_at，应继续复用。

生命周期从：

Execution -> Artifact

提升为：

Execution -> Artifact -> Revision -> Review

不要因为 1.1.0 引入 Revision 就建立另一套文件存储。Artifact 仍然是 DAEP 的关系/状态索引。

## 6. Agent Review

现有字段 review_status、review_comment、reviewed_by_member_id、reviewed_at 可以作为兼容投影。

1.1.0 需要独立表达：
- reviewer
- artifact/revision
- decision
- actor
- decision time
- idempotency
- audit
- rejection/rework linkage

概念模型：

Agent Artifact -> Agent Review
PENDING / APPROVED / REJECTED

Agent Review 不作为用户可拖拽的固定 Workflow Node。

## 7. Gate

现有 project_gates 是配置，不是运行实例。

必须区分：

Gate Definition -> Gate Instance -> Decision Record

Gate Instance 建议最小字段：
- id
- tenant_id
- workflow_run_id
- step_instance_id
- gate_key
- status
- approver_snapshot
- opened_at
- resolved_at

状态：
WAITING -> APPROVED / REJECTED / CANCELLED

Decision Record：
- id
- gate_instance_id
- decision
- decided_by_member_id
- comment
- created_at
- idempotency_key

不实现 ANY / ALL / QUORUM 等复杂聚合。

## 8. Rework

现有系统同时存在 Agent retry、Agent intervention、Workflow Run restart、execution lineage，这些不能互相替代。

1.1.0 明确三层：

Execution Retry
  -> 同一 Step 的执行级重试

Workflow Rework
  -> 创建新的 Step Instance / Artifact Revision

Run Restart
  -> 重新启动整个 Run / lineage

三者不能混成一个状态。

## 9. 发现的架构边界问题

当前 app/workflow_node_schema.py 仍存在历史兼容性质的固定规则：
- DONE 被强制为 SYSTEM；
- REVIEW 被限制为 MANUAL/SYSTEM。

这与 1.1.0 已冻结的原则存在冲突：

用户定义 Workflow，DAEP Runtime 执行；不把固定 SDLC 规则写入 Workflow Runtime。

处理建议：
- 保留合法节点类型、状态机、显式终止语义等真正的 Runtime 约束；
- 不通过 DONE / REVIEW 等名称推导业务角色；
- DONE / REVIEW 应成为普通用户定义的 key；
- 终止行为应由 Workflow Definition 的显式语义决定。

## 10. 第一批真正需要新增的 Runtime 实体

P0：
1. Step Instance
2. Gate Instance
3. Decision Record

P1：
4. Artifact Revision
5. Agent Review Instance（如果现有 artifact review 字段无法满足审计/幂等要求）

暂不新建：
- Agent Execution 表
- Workflow Run 表
- Workflow Agent Artifact 表
- Worker Lease 表
- Retry 表

因为这些已经存在并承载真实运行能力。

## 11. Phase 1 -> Phase 2 的进入条件

必须满足：
- 每一个 Runtime Entity 都只有一个权威数据来源；
- Step Instance 不再由 stage event 隐式模拟；
- Gate Definition 与 Gate Instance 分离；
- Decision Record 不再依赖 event payload 反推；
- Artifact Revision 能表达 rework 历史；
- Agent Review 能独立审计；
- Execution Retry 与 Workflow Rework 分离；
- Run Snapshot 与 Workflow Version 关系明确；
- 不存在固定 SDLC 阶段逻辑。

## 12. 下一步

检查所有现有 API / Store / Orchestrator / Test 对上述实体的引用关系，建立迁移兼容矩阵，明确：
- 哪些旧 API 可以原样保留；
- 哪些 API 需要转调 Runtime Service；
- 哪些查询需要从 stage/event 改为 Step Instance；
- 哪些测试依赖旧状态语义；
- 哪些数据库字段可以继续作为 projection；
- 第一条 Migration 应该最小化到哪些表。
