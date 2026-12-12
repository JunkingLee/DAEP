# DAEP Workflow Gate 与 Agent 产物审核设计

**版本：** v1.1  
**适用分支：** `release/1.0.0-rc9`  
**状态：** 设计基线  
**数据库：** PostgreSQL 17

## 1. 设计目标

DAEP 的 Workflow 核心职责是提供通用的 Workflow 执行能力，而不是在代码中写死一套 SDLC。

用户通过 Workflow 定义自己的 SDLC，包括 Phase、Step、Agent / Human / System 执行方式、顺序、Gate、分支、回退、循环以及 Artifact 关系。

> **用户定义 Workflow，DAEP 负责执行 Workflow。**

Workflow Engine 不得假定某个 Phase 必须存在，也不得假定 Phase 或 Step 必须按照固定顺序执行。

平台只保留运行所必需的基础规则，例如 Agent 必须有明确的人类 Owner、Agent 不能审核自己的产物以及执行与决策必须可追溯；具体 SDLC 由用户配置。

## 2. 核心概念

### 2.1 Phase

Phase 是用户在 Workflow 中定义的业务阶段，例如需求分析、技术设计、研发、测试、发布。

这些只是常见示例，不是 DAEP 固定流程。

### 2.2 Step

Step 是 Workflow 中实际执行的步骤，可以由 Agent、人类成员、系统或 Agent + Human 协作完成。

例如需求分析 Agent、Code Review、测试验收、自动构建、发布准备，都只是用户配置出来的 Step。

### 2.3 Gate

Gate 是 Workflow 中用于控制流程是否继续的决策点。

Gate 不代表独立的 SDLC 阶段，也不应该脱离 Workflow 建立一套固定审批体系。

Gate 的位置、通过路径和驳回路径由 Workflow 配置决定。

## 3. Agent 归属

### 3.1 Agent 永远归属于具体个人

DAEP 中 Agent Owner 是具体的人类成员。

例如：

~~~text
张三
 └── 需求分析 Agent

李四
 └── 设计 Agent

王五
 └── 编码 Agent
~~~

Agent 不以团队、Phase 或 Workflow 作为 Owner。

> **Agent 的归属是稳定的人类责任关系；Agent 被用于哪个 Workflow / Phase / Step，由 Workflow 配置决定。**

### 3.2 Agent 不绑定固定 SDLC 阶段

同一个 Agent 可以被不同 Workflow 或不同 Step 使用。代码不得根据 Agent 名称、Owner 或类型推断其固定业务阶段。

## 4. Agent Review

当 Agent 产生进入正式 Workflow / Task / Artifact 生命周期的交付物时，需要有明确的人类责任成员进行 Agent Review。

典型流程：

~~~text
Agent
  ↓
Artifact
  ↓
Agent Review Gate
  ↓
Agent Owner 对应的人类成员
~~~

Agent 不得审核自己的产物。

审核通过后，当前 Step 完成并由 Workflow 按配置继续；审核驳回后，返回 Workflow 配置的修改 / 执行 Step，重新生成 Artifact 并再次 Review。

具体回退到哪个 Step 不由代码写死。

## 5. 人工 Step 与 Gate

人工审核不应该作为脱离业务流程的额外审批节点，而应该属于 Workflow 中明确配置的 Human Step。

例如 Code Review：

~~~text
研发 Phase
  │
  ├── Coding Agent
  │      ↓
  │   Agent Artifact
  │      ↓
  │   Agent Review
  │
  └── Code Review Step
         ↓
      王五执行
         ↓
      Gate
         ├── APPROVED → 下一 Step
         └── REJECTED → Workflow 指定回退 Step
~~~

这里 Code Review 是一个 Human Step，王五是该 Step 的执行人，Gate 负责控制流程路径。

测试验收、业务确认、发布批准等同样可以由用户配置为 Human Step。

因此不再建立独立的 HUMAN_APPROVAL 业务类型来表达这些场景。

## 6. Workflow 不写死 SDLC

代码不得写入以下类型的固定业务规则：

~~~text
研发必须 Code Review
测试必须 Test Accept
发布必须 Release Approval
Phase 必须按照固定顺序执行
~~~

正确模型是：

~~~text
Workflow Definition
        ↓
    Phase / Step
        ↓
 Agent / Human / System
        ↓
      Gate
        ↓
 Workflow Runtime
        ↓
 按配置继续 / 回退 / 分支 / 循环
~~~

因此用户可以配置完整 SDLC，也可以配置精简流程，甚至配置完全不同的企业流程；Workflow Engine 都应该能够执行。

## 7. 平台基础规则与 Workflow 规则

### 平台基础规则

- Agent 有明确的人类 Owner；
- Agent 不得审核自己的产物；
- Agent 正式产物具备明确的人类审核责任；
- 审核与决策结果可审计；
- 驳回后可以重新执行；
- Runtime 能够正确执行用户定义的路径。

### 用户 Workflow 规则

- 哪些 Phase 存在；
- 哪些 Step 存在；
- Step 顺序；
- 哪些 Step 使用 Agent；
- 哪些 Step 使用人；
- 哪些位置设置 Gate；
- Gate 通过后去哪里；
- Gate 驳回后回哪里；
- 是否存在 Code Review、测试验收、发布批准等 Human Step。

> **平台保证 Workflow 能运行，用户决定 Workflow 应该怎样运行。**

## 8. 项目成员约束

Workflow 中配置的人类执行人 / 审核人应来自当前项目的人类成员。

不得把 Agent 本身作为 Human Step 的执行人或审核人。

如果某成员仍被 Workflow 配置使用，则应先处理相关 Workflow 配置，再从项目中移除该成员。

不建立复杂的 Approval Policy / Approver Eligibility 继承体系。

## 9. 责任模型

| 对象 | 含义 |
|---|---|
| Requirement Owner | 需求责任 |
| Task Assignee | 任务责任 |
| Agent Owner | Agent 责任 |
| Agent Review | Agent 产物的人类审核 |
| Human Step | Workflow 配置的人类执行步骤 |
| Gate | Workflow 路径控制 |

这些关系不应互相自动继承。

具体由 Workflow 配置决定谁执行某个 Human Step，以及某个 Gate 由谁作出决策。

## 10. Gate 状态与审计

Gate 可以支持：

- WAITING
- APPROVED
- REJECTED
- CANCELLED

审核 / 决策记录至少保留：

- workflow_run_id
- step_id / gate_id
- task_id
- member_id
- action
- comment / reject_reason
- created_at

历史记录不可覆盖。

## 11. 完整 Workflow 示例

以下只是用户可以配置的示例，不是 DAEP 的固定 SDLC：

~~~text
需求分析 Phase
  ↓
需求分析 Agent（张三）
  ↓
需求分析 Artifact
  ↓
Agent Review（张三）
  ↓
技术设计 Phase
  ↓
设计 Agent（李四）
  ↓
技术设计 Artifact
  ↓
Agent Review（李四）
  ↓
研发 Phase
  ↓
编码 Agent（王五）
  ↓
Code / MR
  ↓
Agent Review（王五）
  ↓
Code Review Step（赵六）
  ↓
Gate
  ├── APPROVED → 测试
  └── REJECTED → Workflow 指定修改步骤
  ↓
测试 Agent（孙七）
  ↓
测试报告
  ↓
Agent Review（孙七）
  ↓
测试验收 Step（周八）
  ↓
Gate
  ├── APPROVED → 下一配置步骤
  └── REJECTED → Workflow 指定测试 / 修复步骤
~~~

上图中的 Phase、Step、Agent、Human Step、Gate 以及它们之间的顺序，都属于 Workflow Definition。

## 12. 最终设计原则

1. **用户定义 SDLC，DAEP 负责执行。**
2. **代码不得写死固定的 SDLC Phase、Step 或顺序。**
3. **Agent 永远归属于具体个人。**
4. **Agent 不固定绑定某个 Phase 或 Workflow。**
5. **Agent 正式产物必须有明确的人类审核责任。**
6. **Agent 不得审核自己的产物。**
7. **Code Review、测试验收、业务确认、发布批准等属于用户配置的 Human Step，而不是脱离 Workflow 的独立审批体系。**
8. **Gate 只负责控制 Workflow 是否继续、回退或进入其他路径。**
9. **Gate 的具体位置、通过路径、驳回路径由 Workflow 配置决定。**
10. **所有执行与决策保留可追溯审计记录。**
11. **人类执行人 / 审核人必须属于当前项目的人类成员。**
12. **不建立复杂的审批资格继承体系。**

> **DAEP 的核心模型：用户定义 Workflow，Agent 负责执行，人负责承担对应的人类责任，Gate 负责控制流程路径，Workflow Engine 按配置运行。**