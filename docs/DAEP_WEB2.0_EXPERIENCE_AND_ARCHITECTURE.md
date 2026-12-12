# DAEP Web 2.0 体验与系统架构改造方案

> 版本归属：DAEP 1.1.0  
> 适用分支：`develop/1.1.0`  
> 定位：1.1.0 的产品体验与系统架构总纲  
> 原则：Web 2.0 不是独立后续版本，而是本版本 Workflow Runtime 改造的完整产品化落地。

## 1. 方案定位

DAEP 1.1.0 的目标不是在旧 Workflow 页面上增加几个运行状态，而是完成一次从“Workflow 配置平台”到“Workflow 可执行平台”的整体升级。

核心目标：

> **用户定义 Workflow，DAEP Runtime 负责执行，并通过 Web 2.0 体验让用户能够设计、运行、观察、参与、审核、决策、返工和追溯整个过程。**

整体模型：

```text
Workflow Definition
        ↓
Workflow Version
        ↓
Workflow Run
        ↓
Step Instance
   ┌────┼──────────────┐
 Agent  Human        System
   ↓      ↓             ↓
Execution / Action
   ↓
Artifact / Revision
   ↓
Agent Review
   ↓
Gate / Decision
   ↓
Next Step
   ↓
Rework / Loop
   ↓
Execution Center
```

Web 2.0 与 Runtime 必须使用同一套领域模型，禁止前端继续基于旧的 stage/event 猜测运行状态。

## 2. 1.1.0 总体改造范围

### 2.1 系统架构

- Workflow Definition / Version / Run 分离
- Workflow Snapshot
- Step Instance
- Agent / Human / System Execution
- Artifact / Artifact Revision
- Agent Review
- Gate Instance
- Decision Record
- Rework / Loop
- Runtime State Machine
- Runtime API / Service
- 权限、审计、幂等、并发
- PostgreSQL 17 唯一运行时数据库标准

### 2.2 Web 2.0 产品体验

- DAEP 全局工作台
- Workflow Designer
- Workflow Version / Publish
- Workflow Run
- Workflow Execution Center
- Run Timeline
- Step Detail
- Agent / Human / System Actor 展示
- Agent Owner 展示
- Execution Detail
- Artifact / Revision
- Agent Review
- Human Step
- Gate / Decision
- Rework / Loop 可视化
- Runtime History
- Audit / Event
- 异常、失败、重试、Intervention
- Run Restart / Lineage
- Runtime 状态实时刷新

以上均属于 1.1.0 范围。

## 3. Web 2.0 体验原则

### 3.1 Runtime First

所有运行页面的数据必须来自真实 Runtime：

```text
Web UI
  ↓
Runtime API
  ↓
Runtime Service
  ↓
Step / Gate / Execution / Artifact
  ↓
PostgreSQL
```

禁止：

- 静态模拟运行数据；
- 前端根据 stage 名称推断状态；
- 前端自行推断下一节点；
- 前端复制一套 Workflow Runtime 状态机。

### 3.2 用户定义 Workflow

DAEP 不规定固定 SDLC。

用户可以定义：

- Phase；
- Step；
- Actor；
- Agent；
- Human；
- System；
- Gate；
- Branch；
- Loop；
- Rework。

DAEP 只负责执行配置，并执行真正的平台运行约束。

禁止通过名称推断业务语义，例如：

- `DONE` 必须是 SYSTEM；
- `REVIEW` 必须是 MANUAL；
- 开发阶段必须 Code Review；
- 测试阶段必须 Test Acceptance；
- 发布阶段必须 Release Approval。

### 3.3 Agent / Human / System 统一体验

Workflow 中所有实际执行动作都表现为 Step。

```text
Step
 ├── Agent
 ├── Human
 └── System
```

Agent Owner 是负责 Agent 输出的人员，但 Owner 不因此自动获得项目全部审批权限。

Agent 不能审核自己的正式产物。

### 3.4 Agent Review

Agent Review 不是用户拖入 Workflow 的固定节点，而是平台对正式 Agent Artifact 的运行约束。

```text
Agent Step
   ↓
Agent Execution
   ↓
Artifact
   ↓
Artifact Revision
   ↓
Agent Review
   ├── APPROVED → Step 可完成
   └── REJECTED → 配置的 Rework 路径
```

Review 必须能够追踪：

- reviewer；
- artifact / revision；
- decision；
- comment；
- decision time；
- idempotency；
- audit；
- rework linkage。

### 3.5 Human Step

Human 操作是普通 Workflow Step。

例如：

```text
Coding Agent
    ↓
Code Artifact
    ↓
Agent Review
    ↓
Code Review Human Step
    ↓
Gate
```

“Code Review”不是平台固定业务节点，而是用户配置出来的 Human Step。

## 4. Workflow Designer

Designer 是 Web 2.0 的配置入口。

### 4.1 Designer 核心能力

- Phase 管理
- Step 创建、编辑、删除
- Actor 配置
- Agent 绑定
- Human Actor 配置
- System Actor 配置
- Artifact 规则
- Agent Review 责任
- Gate 配置
- Branch
- Loop
- Rework Path
- Step 输入/输出
- Workflow Version
- Draft / Published
- Version Diff
- Publish

### 4.2 Designer 与 Runtime 的边界

```text
Designer
   ↓
Workflow Definition
   ↓
Workflow Version
   ↓
Publish
   ↓
Runtime Snapshot
   ↓
Workflow Run
```

已运行的 Run 不受后续 Workflow 编辑影响。

## 5. Workflow Execution Center

Execution Center 是 1.1.0 Web 2.0 的核心页面。

它不是简单的“任务列表”，而是 Runtime 的可视化控制台。

### 5.1 Run 列表

显示：

- Workflow；
- Version；
- Run；
- Project；
- Task；
- 当前 Step；
- Run Status；
- 当前 Actor；
- Started At；
- Updated At；
- 风险/异常；
- 最近操作。

### 5.2 Run 详情

推荐采用：

```text
┌──────────────────────────────────────────────┐
│ Workflow Run                                  │
│ status / version / project / task             │
├──────────────────────────────────────────────┤
│ Timeline / Flow                               │
│                                               │
│ ✓ Step 01  Agent                              │
│      └─ Artifact → Review ✓                   │
│                                               │
│ ✓ Step 02  Human                              │
│                                               │
│ ● Gate 01  WAITING                            │
│      └─ waiting for reviewer                  │
│                                               │
│ ○ Step 03  Agent                              │
│                                               │
│ ↺ Rework                                      │
├──────────────────────────────────────────────┤
│ Current Step Detail                           │
│ Actor / Execution / Artifact / Review / Gate  │
└──────────────────────────────────────────────┘
```

### 5.3 Step Detail

用户能够看到：

- Step 定义；
- Step Instance；
- attempt；
- Actor；
- Agent；
- Owner；
- Execution；
- execution status；
- retry；
- intervention；
- Artifact；
- Revision；
- Review；
- Gate；
- 输入；
- 输出；
- 时间；
- 操作历史。

### 5.4 Actor 展示

每一步明确显示：

- 谁执行；
- 是 Agent / Human / System；
- 如果是 Agent，显示 Agent Owner；
- 如果是 Human，显示实际项目成员；
- 是否正在等待人；
- 当前责任人是谁。

## 6. Rework / Loop 体验

Rework 不是简单把状态改回去。

```text
Step Instance #01
   ↓
Artifact Revision #01
   ↓
Review REJECTED
   ↓
Rework
   ↓
Step Instance #02
   ↓
Artifact Revision #02
   ↓
Review
```

UI 必须保留历史，而不是覆盖 #01。

用户能够看到：

- 原始 Step；
- Reject 原因；
- Rework 目标；
- 新 Step Instance；
- 新 Artifact Revision；
- 前后版本差异；
- 谁做出的决定；
- 整个 Loop 路径。

## 7. Gate / Decision 体验

Gate 是 Runtime 控制点。

状态：

```text
WAITING
   ├── APPROVED
   ├── REJECTED
   └── CANCELLED
```

Execution Center 应明确展示：

- Gate 定义；
- 当前 Gate Instance；
- Approver Snapshot；
- 当前等待谁；
- Decision；
- Decision Maker；
- Comment；
- Decision Time；
- 后续路径。

Gate 不实现复杂 ANY / ALL / QUORUM 审批聚合。

### 7.1 权限原则

- 配置的 Human Actor 必须是当前项目成员；
- Gate Decision 只能由授权成员执行；
- Agent Owner 不自动获得所有项目 Gate 权限；
- Agent 不能审批自己的正式产物；
- 权限判断必须由 Runtime/API 强制执行，不能只依赖 UI。

## 8. Runtime Timeline

Timeline 是 Web 2.0 的关键体验。

需要能够串起：

```text
Run Started
    ↓
Step Created
    ↓
Execution Started
    ↓
Artifact Created
    ↓
Revision Created
    ↓
Review Requested
    ↓
Review Approved / Rejected
    ↓
Step Completed
    ↓
Gate Opened
    ↓
Decision
    ↓
Next Step
    ↓
Rework / Loop
```

Timeline 是审计与用户体验的统一入口，但不可变的业务状态仍以 Runtime 实体为准。

## 9. 异常与运行控制

Web 2.0 必须支持 Runtime 异常可视化：

- Execution FAILED；
- Execution RETRY；
- Worker Lease；
- Intervention；
- Step FAILED；
- Gate 异常；
- 权限异常；
- Runtime Exception；
- Run Restart；
- Restart Lineage。

区分三个概念：

| 类型 | 含义 |
|---|---|
| Execution Retry | 同一个 Step 的执行级重试 |
| Workflow Rework | 新建 Step Instance / Artifact Revision |
| Run Restart | 整个 Run 的重新启动与 lineage |

UI 不得把三者混成一个“重新执行”。

## 10. 数据与领域模型

1.1.0 Web 2.0 的核心对象：

```text
Workflow Definition
   ↓
Workflow Version
   ↓
Workflow Run
   ├── Step Instance
   │     └── Execution
   ├── Artifact
   │     └── Artifact Revision
   │           └── Agent Review
   └── Gate Instance
         └── Decision Record
```

现有：

- Workflow Run；
- Agent Execution；
- Agent Artifact；
- Worker / Lease / Retry；
- Workflow Event；
- Orchestrator；

优先复用。

不建立第二套 Run / Execution / Artifact Runtime。

## 11. API 与前端架构

推荐：

```text
Web 2.0
   ↓
API Adapter
   ↓
Runtime Service
   ↓
Domain / State Machine
   ↓
Repository / Store
   ↓
PostgreSQL 17
```

前端页面按领域组织：

```text
Workflow
 ├── Designer
 ├── Versions
 └── Runs

Run
 ├── Overview
 ├── Flow
 ├── Timeline
 ├── Steps
 ├── Artifacts
 ├── Reviews
 ├── Gates
 ├── Decisions
 └── Audit
```

## 12. 当前版本实施路线

### Phase 1：Runtime Domain Model

- Step Instance
- Gate Instance
- Decision Record
- Artifact Revision
- Agent Review
- Runtime Service

### Phase 2：Runtime State Machine

- Step 状态
- Execution 与 Step 绑定
- Gate 状态
- Review 状态
- 幂等
- 并发
- 权限

### Phase 3：Execution Semantics

- Agent Step
- Human Step
- System Step
- Artifact
- Review
- Gate
- Branch
- Loop
- Rework

### Phase 4：Runtime API

- Workflow Version
- Run
- Step
- Execution
- Artifact
- Review
- Human Step
- Gate
- Decision
- Rework
- History

### Phase 5：Web 2.0

- Workflow Designer
- Version / Publish
- Run Center
- Execution Center
- Run Detail
- Timeline
- Step Detail
- Agent / Human / System
- Artifact / Revision
- Review
- Gate / Decision
- Rework / Loop
- Exception / Intervention
- Restart Lineage

### Phase 6：E2E / Stabilization

- PostgreSQL 17
- Runtime Integration Test
- Browser E2E
- 权限 / RLS
- 并发 / 幂等
- UI 与真实 Runtime 数据一致性
- CI 全绿

## 13. 1.1.0 明确不包含

本方案不包含企业工具运行时接入：

- TAPD；
- GitLab；
- CI/CD；
- 企业连接器体系；
- 跨企业系统同步。

这些属于后续版本的外部系统集成范围，不影响本方案在 1.1.0 的完整实施。

## 14. 完成定义

DAEP 1.1.0 完成时，用户应该能够：

1. 在 Web 2.0 Designer 中定义 Workflow；
2. 创建并发布 Workflow Version；
3. 创建 Workflow Run；
4. 在 Execution Center 查看真实运行；
5. 清楚看到每个 Step 谁参与；
6. 区分 Agent / Human / System；
7. 看到 Agent Owner；
8. 看到 Execution；
9. 看到 Artifact / Revision；
10. 完成 Agent Review；
11. 完成人工 Step；
12. 执行 Gate Decision；
13. 看到 Branch；
14. 看到 Rework / Loop；
15. 查看完整 Timeline；
16. 查看异常、Retry、Intervention；
17. 查看 Run Restart Lineage；
18. 追溯所有历史实例；
19. 不因 Workflow 后续修改影响已运行 Run；
20. 整个 UI 与 Runtime 使用同一真实数据模型。

## 15. 核心结论

DAEP 1.1.0 不是“先做 Runtime，Web 2.0 以后再做”。

正确关系是：

```text
             DAEP 1.1.0
                  │
       ┌──────────┴──────────┐
       │                     │
  Runtime Architecture   Web 2.0 Experience
       │                     │
       └──────────┬──────────┘
                  ↓
        Workflow 可执行平台
```

**Web 2.0 是 Runtime 的产品化表现，Runtime 是 Web 2.0 的系统基础，两者必须在同一个版本内协同完成。**
