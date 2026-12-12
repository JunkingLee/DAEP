# DAEP 1.1.0 技术实施地图

> 基线：`develop/1.1.0`，由 `release/1.0.0-rc9` 开出  
> 目标：在不破坏 1.0.0 基线的前提下，把现有 Workflow 能力收敛为可版本化、可执行、可审核、可回退、可观测的 Workflow Runtime。  
> 本版本不包含 TAPD / GitLab / CI/CD 等企业现有工具的运行时接入；这些能力留到后续版本。

## 1. 现状盘点结论

### 1.1 已存在、优先复用

| 能力 | 当前实现 | 1.1.0 策略 |
|---|---|---|
| Workflow Template | `workflow_templates` + 配套 API | 复用并作为 Definition/Template 基础 |
| Workflow Node Schema | `workflow_node_schema.py` | 扩展，不重新造节点模型 |
| Workflow Run | `workflow_runs` + `workflow_run_events` | 复用并演进为 Runtime Run |
| Workflow Snapshot | `workflow_snapshot_json` + SHA-256 | 复用，补足 Version/Snapshot 语义 |
| Agent Execution | `workflow_agent_executions` | 复用并统一为 Step Execution |
| Agent Runtime | `workflow_agent_runtime.py` | 复用，隔离 Runtime Orchestration |
| Agent Artifact | `workflow_agent_execution_artifacts` | 复用并扩展 Revision / Review 生命周期 |
| Agent Artifact Review | 现有 review 状态字段 | 复用，补齐正式 Agent Review 责任模型 |
| Retry / Lease / Worker | RC63-RC94 已有能力 | 作为 Agent Execution 基础设施，不重建 |
| Workflow Orchestrator | `workflow_orchestrator.py` | 复用并收敛为 Runtime 决策层 |
| Workflow Run Restart | restart lineage / idempotency 已存在 | 复用 |
| Tenant/RLS | 现有 Runtime 表均有租户隔离设计 | 新表保持同一安全边界 |
| Web2.0 | 已有 Workflow Designer / API / 类型体系 | 作为 1.1.0 正式产品体验范围，演进为 Runtime 驱动的 Designer + Execution Center，不推倒重做 |

### 1.2 已存在但语义不足，需要扩展

| 能力 | 当前不足 | 1.1.0 处理 |
|---|---|---|
| Workflow Definition / Version | 当前模板、快照和运行记录存在，但版本语义需要统一 | 增加明确的 Definition / Version 边界 |
| Step Instance | 当前主要以 stage/execution 记录表达 | 增加独立运行实例语义 |
| Human Step | 已有 MANUAL 节点，但缺少统一 actor/runtime 生命周期 | 增加 Human Step Execution |
| Gate Instance | 已有项目 Gate 配置，但需与一次 Run 的 Gate 生命周期分离 | 新增运行时 Gate Instance |
| Decision Record | 现有事件不能替代不可变 Gate 决策记录 | 新增 |
| Artifact Revision | 当前有 artifact metadata，但 Revision 与返工轮次关系不足 | 新增/扩展 Revision 关系 |
| Agent Review | 当前主要是 artifact review 状态 | 增加 reviewer responsibility、幂等、审计和 Run 关联 |
| Rework / Loop | 已有 restart / intervention / orchestration 能力，但缺少统一 Workflow rework 语义 | 在 Runtime 层统一 |
| Runtime State Machine | 当前状态分散在 Run / Agent Execution / Worker 等层 | 建立 Run/Step/Gate 的明确状态边界 |

### 1.3 明确不在 1.1.0 新建

- TAPD Workflow 驱动 / 双向同步
- GitLab MR / 工程证据的 Runtime 驱动
- CI/CD Runtime 调度
- 企业工具统一连接器体系
- 通用内部文件存储
- 复杂审批聚合（ANY / ALL / QUORUM）
- 复杂审批资格继承
- 独立 `HUMAN_APPROVAL` 业务节点
- 固定 SDLC Phase / Step 规则

## 2. 现有代码的重要发现

当前仓库已经不是一个“从零实现 Workflow Runtime”的状态。

已经存在：

- Workflow Template；
- Workflow Node Schema；
- Workflow Run；
- Workflow Run Event；
- Workflow Agent Execution；
- Agent Worker / Lease / Retry / Intervention；
- Workflow Agent Execution Artifact；
- Artifact Review；
- Workflow Orchestrator；
- Workflow Run Snapshot Integrity；
- Workflow Run Restart Lineage。

因此 1.1.0 的首要任务不是继续堆新表，而是：

> **把已经存在的 Workflow 能力从“按历史版本逐步增加的功能集合”，收敛为一套统一的 Runtime 模型。**

## 3. 1.1.0 Runtime 目标模型

```text
Workflow Definition
        |
        +-- Workflow Version
                 |
                 +-- Workflow Run
                        |
                        +-- Step Instance
                        |      |
                        |      +-- Agent Execution
                        |      +-- Human Execution
                        |      +-- System Execution
                        |
                        +-- Artifact
                        |      +-- Artifact Revision
                        |      +-- Agent Review
                        |
                        +-- Gate Instance
                               +-- Decision Record
```

核心原则：

1. 用户定义 Workflow，DAEP Runtime 执行。
2. Phase / Step / Gate 的位置和顺序不写死。
3. Agent 归属于具体人类 Owner。
4. Agent 正式产物的 Review 是平台运行约束。
5. Agent 不能审核自己的产物。
6. Human Step 是普通 Workflow Step，不建立独立审批体系。
7. Gate 是运行时控制点，不是固定 SDLC 节点。
8. Rework 创建新的 Step Instance / Revision，不覆盖历史。
9. Run 绑定 Workflow Version，并使用运行时快照。
10. 运行时状态、决策、审计均可追溯。

## 4. 开发阶段重新排序

### Phase 0：现状盘点与 Runtime 边界冻结
**状态：本轮已完成**

输出：
- 本技术实施地图；
- 已有能力复用清单；
- 新增能力清单；
- 1.1.0 非目标清单。

### Phase 1：Runtime Domain Model
目标：
- Definition / Version；
- Run；
- Step Instance；
- Execution；
- Artifact Revision；
- Agent Review；
- Gate Instance；
- Decision Record。

先完成数据库和领域服务，不先做大 UI。

### Phase 2：Runtime State Machine
目标：
- Step 状态；
- Agent / Human / System Execution 状态；
- Gate WAITING / APPROVED / REJECTED / CANCELLED；
- 幂等；
- 并发；
- 事务边界；
- Run / Step / Gate 状态推进。

### Phase 3：Execution Semantics
目标：
- Agent Step；
- Human Step；
- System Step；
- Agent Review；
- Artifact 完成条件；
- Gate；
- Branch；
- Loop；
- Rework。

这一阶段必须验证“用户定义什么，Runtime 就执行什么”，不能加入固定 SDLC 假设。

### Phase 4：Runtime API
目标：
- 发布 Workflow Version；
- 创建 Run；
- 查看 Run；
- 推进 Step；
- 创建/完成 Execution；
- 创建 Artifact Revision；
- Agent Review；
- Human Step；
- Gate Decision；
- Rework；
- Run History。

### Phase 5：Web 2.0 Workflow Experience
目标：
- 完整落地《DAEP Web 2.0 体验与系统架构改造方案》；
- Workflow Designer；
- Workflow Version / Publish；
- Run 列表与详情；
- Execution Center；
- Run Timeline；
- Step Detail；
- Agent / Human / System Actor；
- Artifact / Revision；
- Agent Review；
- Human Step；
- Gate / Decision；
- Rework / Loop；
- Exception / Intervention；
- Restart Lineage；
- UI 全部基于真实 Runtime 数据。

### Phase 6：稳定化
目标：
- Run 列表；
- Run 详情；
- 当前 Step；
- Actor / Agent / Owner；
- Artifact / Revision；
- Review；
- Gate；
- Decision；
- Rework；
- 完整执行时间线。

UI 必须基于真实 Runtime 数据，不做静态演示模型。

### Phase 6：稳定化
目标：
- PostgreSQL 17 Migration；
- 单元测试；
- Runtime 集成测试；
- E2E；
- Browser E2E；
- 并发 / 幂等验证；
- 权限 / RLS 验证；
- 运行快照一致性；
- CI 全绿；
- 1.1.0 发布准备。

## 5. 第一阶段数据库方向

在正式新增 Migration 前，先以现有表为基础做一次字段/约束矩阵，原则：

- 不重复创建已有的 Workflow Run / Agent Execution / Artifact 表；
- 能扩展现有模型就扩展；
- 只有缺失的 Runtime 概念才新建表；
- 所有新表 PostgreSQL 17 only；
- 所有租户数据保持 RLS；
- 所有关键状态变化保留审计；
- 所有新 Runtime 表必须明确主键、租户边界、项目边界和时间字段；
- 不建立第二套 Workflow Runtime 数据源。

预计需要新增或明确的 Runtime 概念：

- Workflow Version；
- Step Instance；
- Gate Instance；
- Decision Record；
- Artifact Revision / Review Instance（若现有 artifact 表无法完整表达）。

具体表名和字段不在没有完成字段矩阵前提前锁死。

## 6. API 分层原则

不要继续把所有 Runtime 逻辑堆入 `app/main.py`。

建议形成：

```text
API Adapter
   |
Runtime Service
   |
Domain / State Machine
   |
Repository / Store
   |
PostgreSQL
```

现有：

- `workflow_run_api.py`
- `workflow_run_store.py`
- `workflow_agent_execution_api.py`
- `workflow_agent_execution_store.py`
- `workflow_orchestrator.py`

优先作为迁移和复用对象，而不是平行建立第二套 API。

## 7. Execution Center 边界

1.1.0 Execution Center 只负责展示和操作 DAEP Runtime。

本版本不负责：

- TAPD 操作；
- GitLab 操作；
- CI/CD 操作；
- 企业系统跨平台同步。

后续版本再通过 Runtime Adapter / Connector 将这些系统接入。

## 8. 第一条必须跑通的验收链

1. 用户发布 Workflow Version；
2. 创建 Workflow Run；
3. Runtime 创建第一个 Step Instance；
4. Agent / Human / System 执行；
5. Agent 产生正式 Artifact；
6. Artifact 创建 Revision；
7. Agent Review；
8. Review APPROVED；
9. Step 完成；
10. 进入配置的下一 Step；
11. Human Step 完成；
12. Gate WAITING；
13. 合法成员作出 APPROVED；
14. Runtime 进入下一配置路径；
15. REJECTED 场景进入配置的 Rework Step；
16. 新建 Step Instance；
17. 新建 Artifact Revision；
18. 保留全部历史；
19. Execution Center 能完整展示上述过程。

这条链跑通之前，不进入企业工具接入。

## 9. 1.1.0 完成定义

1. 不依赖固定 SDLC。
2. 不依赖 TAPD / GitLab / CI/CD。
3. Workflow Version 可以稳定启动 Run。
4. Run 可以按配置创建 Step Instance。
5. Agent / Human / System 均有明确执行语义。
6. Agent 正式 Artifact 能进入 Review 生命周期。
7. Gate 能安全完成决策。
8. Reject 能进入配置的 Rework。
9. 历史实例不可覆盖。
10. 幂等 / 并发控制有效。
11. 权限和 RLS 有效。
12. Execution Center 能还原真实 Runtime。
13. PostgreSQL 17 CI 全绿。
14. Python 3.11 CI 全绿。

## 10. Web 2.0 总纲

1.1.0 的 Web 2.0 产品与架构总纲见：`docs/DAEP_WEB2.0_EXPERIENCE_AND_ARCHITECTURE.md`。
该文档与本技术实施地图共同构成 1.1.0 的版本范围；Runtime 与 Web 2.0 必须协同完成。

## 11. 下一步

Phase 0 已完成，当前继续进入 **Phase 1：Runtime Domain Model / Phase 2：Runtime State Machine**，并在后续同步推进 Web 2.0 Runtime Experience。

但 Phase 1 的第一项工作仍然不是立即写 Migration，而是完成：

> **现有 Workflow / Run / Agent Execution / Artifact 的字段与状态矩阵。**

输出将明确：

- 哪些字段直接复用；
- 哪些字段需要迁移；
- 哪些字段需要拆分；
- 哪些状态需要统一；
- 哪些新实体真正需要建表；
- 新旧 API 如何逐步收敛。

完成字段矩阵后，再生成第一组 1.1.0 Alembic Migration。


## Phase 2 implementation status

Phase 2 now binds the existing Agent Execution infrastructure to the Runtime Step Instance model without creating a second execution table.

Implemented:
- `workflow_agent_executions.step_instance_id` with a PostgreSQL FK to `workflow_step_instances`.
- New Agent Executions automatically resolve the active Step Instance for the same Workflow Run and stage.
- Explicit Step Instance binding is supported when the execution plan carries `step_instance_id`.
- Execution retry lineage preserves the same Step Instance; retry does not create a new Workflow Step.
- Execution API projections expose `step_instance_id`.
- Agent artifact review approval can complete the bound Agent Step only after the Worker reports success and all formal execution artifacts are approved.
- Agent artifact rejection marks the current Step Instance `REJECTED`; Workflow rework is responsible for creating the next Step Instance and preserving history.
- PostgreSQL regression coverage verifies Execution -> Step Instance -> Artifact Revision -> Agent Review -> Step completion.

This is the first concrete Runtime chain for the 1.1.0 Web 2.0 Execution Center. The UI should consume Step Instance identity rather than infer execution state from `current_stage_key`.


## 12. Gate / Next Step / Rework Runtime 进展

1.1.0 已开始把“Step 完成后如何继续”从事件推断收敛到 Runtime Service。

当前运行语义：

```text
Step COMPLETED
    |
    +-- 无 Gate
    |     |
    |     +-- 单一 next_key -> 创建 READY Step Instance
    |     |
    |     +-- 多 next_keys -> 等待显式分支选择
    |
    +-- 配置 Gate
          |
          +-- 创建 Gate Instance
          +-- 快照 approver
          |
          +-- APPROVED -> approved_next_key
          |
          +-- REJECTED -> rejected_next_key
                              |
                              +-- 新 Step Instance
                                  rework_of_step_instance_id = 原 Step
```

Gate 路径属于 Workflow Node 的 `node_config.gate`，最小配置包含：

- `enabled`
- `key`
- `approver_member_ids`
- `approved_next_key`
- `rejected_next_key`

Runtime 在 Gate Instance 创建时校验配置的审批人必须是当前项目的人类成员，并保存审批人快照；后续项目成员变化不会改写已创建的 Gate Instance。

Gate 决策仍保持：

- WAITING -> APPROVED / REJECTED；
- 决策幂等；
- 并发下只有一个状态转换成功；
- REJECTED 必须提供原因；
- 驳回重新进入 Workflow 配置的 Step，不覆盖历史 Step Instance。

Agent Execution / Agent Review 在 Step 完成后也会调用同一 Runtime continuation，因此 Execution Center 后续可以统一展示 Agent、Human、System Step 的真实推进链。

当前尚未把“多分支自动选择”写成固定业务规则；多个 `next_keys` 会进入 `branch_selection_required`，后续由用户定义的 Condition / Gate 运行语义负责选择路径。


## Phase 5: Workflow Execution Center Runtime Read Model

1.1.0 now exposes a dedicated read-only runtime aggregation endpoint:

- GET /api/v1/projects/{project_id}/workflow-runs/{run_id}/execution-center
- implementation: app/workflow_execution_center_read_model.py
- route: app/workflow_run_api.py

The read model is a projection over existing runtime facts; it is not a second persistence model.

### Returned runtime facts

- Workflow Run summary and immutable snapshot
- Step Instance history, including rework lineage
- Agent Execution and retry lineage
- Human Step Execution
- Artifact and Artifact Revision
- Agent Review
- Gate Instance and Gate Decision
- Agent execution events
- intervention state already attached to Agent Execution
- deterministic unified timeline

### Runtime UI boundary

The Web 2.0 Execution Center should consume this endpoint as its primary runtime read model instead of reconstructing a Run by joining unrelated APIs in the browser.

The endpoint deliberately keeps workflow_run.current_stage_key as a display/compatibility projection. The authoritative active runtime object is the Step Instance.

### Ordering

Timeline ordering is deterministic by at, then kind, then id. No business-stage ordering is inferred from names or fixed SDLC assumptions.

### Source-of-truth rule

The read model reads the existing Workflow Runtime tables and the immutable Workflow Run snapshot. It does not introduce a duplicate event store, duplicate execution table, or generic artifact store.



## Execution Center Runtime Actions

The Web 2.0 Execution Center is now an operational surface, not only a read-only trace.

Supported runtime actions:

- Agent Artifact Review: APPROVED / REJECTED
- Human Step: start / complete for the configured current member
- Gate Decision: APPROVED / REJECTED
- after each action the page reloads the unified Runtime Read Model

All actions continue through the Runtime Service/API boundary. The Web UI does not mutate runtime tables directly and does not infer a next step.

Agent Review remains a human responsibility. Gate rejection requires a reason and follows the configured rejected path. No fixed SDLC stage or default approver is introduced.


## Branch / Loop Runtime Boundary

Multi-branch continuation is now explicit:

- A Step with multiple configured `next_keys` does not auto-select a target.
- Runtime returns `branch_selection_required`.
- An authorized project member selects one configured target through the Runtime API.
- The selected target is validated against the immutable Workflow Run snapshot.
- The selection is recorded as a Run Event and activates only that configured Step.

This keeps branching as Workflow configuration rather than a hardcoded SDLC rule.

Rework remains distinct from branch selection:

- Branch selection chooses one normal configured outgoing path.
- Gate rejection creates a new Step Instance with `rework_of_step_instance_id`.
- Agent execution retry stays within the same Step Instance.
- Workflow Run restart remains Run-level lineage.

The Execution Center now exposes configured multi-branch candidates and performs selection through the Runtime API.

### Loop / Rework Lineage Read Model

The Execution Center now exposes loop history without flattening it into the current Step:

- `rework_links` identifies the parent Step Instance and the newly created rework Step Instance.
- `rework_chains` provides presentation-oriented lineage pairs; Step Instance rows remain authoritative.
- `branch_selections` exposes explicit branch choices recorded by Runtime.
- historical Step / Artifact / Review records remain immutable.
- repeated rework creates additional Step Instances, so `A -> B -> A(rework) -> B` remains visible as history rather than becoming one overwritten `A` row.

The UI uses these fields to show a dedicated **Workflow Loop / Rework** section and a **Branch / Loop decision trail**. This is a visualization of runtime facts, not a second workflow graph.

The runtime boundary therefore remains:

`Workflow Definition -> Run Snapshot -> Step Instance -> Execution / Human Step -> Artifact / Review -> Gate / Branch Decision -> Next Step / Rework`

No fixed SDLC loop is introduced. Any loop exists only because the user-configured Workflow path or Gate decision points back to a configured Step.

### Runtime State / Run Completion Boundary

Runtime completion is driven by the configured Workflow path, not by a fixed SDLC stage name:

- `Step Instance` owns Step lifecycle: READY / RUNNING / PAUSED / COMPLETED / REJECTED / FAILED / CANCELLED.
- Agent retry remains execution-level and does not create a new Step Instance.
- Intervention changes the current Step between PAUSED and RUNNING without rewriting historical executions.
- Gate state is independent: WAITING / APPROVED / REJECTED / CANCELLED.
- A multi-branch Step remains blocked until an explicit configured branch is selected.
- A completed Step with no configured `next_keys` is a terminal Workflow path and completes the Run.
- A configured next Step activates the Run again according to that target's `run_status` projection; no business-stage name is interpreted.
- Gate decisions without a configured target do not invent a next path; the Run remains governed by the configured runtime state.

The important boundary is therefore:

`Execution Retry != Step Rework != Intervention Pause/Resume != Workflow Run Restart`

Each operation preserves its own history and lineage.

