# DAEP Workflow Gate 与 Agent 产物审核设计

**版本：** v1.0  
**适用分支：** `release/1.0.0-rc9`  
**状态：** 设计基线  
**数据库：** PostgreSQL 17

## 1. 设计目标

DAEP 需要同时解决两个不同问题：

1. Agent 执行后，谁对 Agent 产物负责并进行人工审核；
2. Workflow 在特定位置是否需要一个额外的人类决策关卡。

为避免把 Requirement Owner、Task Assignee、Agent Owner 与审批人混为一谈，DAEP 将责任归属与 Gate 明确分离。

核心原则：

> **Agent 执行 → Agent 产物 → 对应人类成员审核 → Gate 通过 → Workflow 继续。**

## 2. 核心概念

### 2.1 Phase

Phase 表示 SDLC 中的业务阶段，例如：

- 需求分析
- 技术设计
- 研发
- 测试
- 需求验收
- 发布

Phase 是业务组织概念，不直接等同于审批节点。

### 2.2 Step

Step 是 Workflow 中实际执行的步骤，例如：

- Agent 分析需求
- Agent 编写代码
- Agent 执行测试
- 人工确认
- 系统构建

### 2.3 Gate

Gate 是阻止 Workflow 自动继续执行的决策节点。

DAEP 中 Gate 分为两类：

- `AGENT_REVIEW`：Agent 产物的人类审核 Gate，强制；
- `HUMAN_APPROVAL`：Workflow 按需配置的额外人工审批 Gate，可选。

## 3. Agent 产物审核规则

### 3.1 强制人类审核

凡 Agent 产生需要进入正式 Task / Workflow / Artifact 生命周期的交付物，都必须经过对应 Agent 人类责任成员审核。

流程：

```text
Agent
  ↓
Artifact
  ↓
AGENT_REVIEW Gate
  ↓
Agent 对应人类成员
```

Agent 不得审核或批准自己的产物。

### 3.2 审核通过

审核通过后：

```text
Agent Artifact
  ↓
AGENT_REVIEW
  ↓
APPROVED
  ↓
当前 Step 完成
  ↓
Workflow 继续
```

### 3.3 审核驳回

审核驳回必须保留原因，并允许 Workflow 返回执行/修改步骤：

```text
Agent Artifact
  ↓
AGENT_REVIEW
  ↓
REJECTED
  ↓
返回 Agent 执行/修改
  ↓
重新生成 Artifact
  ↓
再次 AGENT_REVIEW
```

每一次审核均保留独立审计记录，不覆盖历史记录。

## 4. AGENT_REVIEW Gate 的审批人

`AGENT_REVIEW` 的审批人不是 Workflow 任意配置的普通审批人，而是 Agent 对应的人类责任成员。

因此：

- Agent Owner 是 Agent 责任人；
- Agent Owner 不能因为拥有 Agent 就自动获得所有 Workflow Gate 的审批权；
- 但对于该 Agent 产生的正式交付物，Agent Owner 必须承担人类审核责任；
- Agent 本身不能作为审批人。

## 5. HUMAN_APPROVAL Gate

某些企业流程需要在 Agent 产物审核之外增加独立的人类决策，例如：

- 独立 Code Review；
- 架构评审；
- 生产发布批准；
- 业务需求最终验收。

此时 Workflow 可以配置 `HUMAN_APPROVAL` Gate。

审批目标可以是：

1. 当前项目中的指定人类成员；
2. 当前项目中的项目角色。

审批目标必须属于当前项目的人类成员范围。

不建立额外的 Approval Policy / Approver Eligibility 权限体系。

## 6. Agent Review 与 Human Approval 的区别

| 类型 | 是否强制 | 审批人 | 解决的问题 |
|---|---|---|---|
| AGENT_REVIEW | 是 | Agent 对应人类成员 | Agent 的产物是否有人负责并审核 |
| HUMAN_APPROVAL | 否 | Workflow 指定项目成员/角色 | 流程是否需要额外的人类决策 |

因此：

> **Agent 产物审核是固定规则；额外人工审批是 Workflow 的可选能力。**

## 7. 研发阶段示例

例如李四负责研发任务，李四的 Coding Agent 执行研发：

```text
研发 Phase
  ↓
李四的 Coding Agent
  ├─ 分析代码
  ├─ 修改代码
  ├─ 执行测试
  └─ 生成 MR / Artifact
        ↓
AGENT_REVIEW Gate
        ↓
李四审核
   ┌────┴────┐
   ↓         ↓
APPROVE    REJECT
   ↓         ↓
研发完成    Agent 修改
   ↓         └──→ 重新审核
测试阶段
```

研发 Phase 不需要再额外设置一个“研发阶段审批人”。

只有当企业明确要求独立 Code Review 等额外治理时，才增加：

```text
Agent
  ↓
李四审核 Agent 产物
  ↓
Code Review HUMAN_APPROVAL
  ↓
王五审核
  ↓
测试
```

## 8. 完整 SDLC 示例

```text
需求分析
  ↓
技术设计
  ↓
研发
  ↓
李四的 Agent
  ↓
AGENT_REVIEW：李四
  ↓
测试
  ↓
Test Agent
  ↓
AGENT_REVIEW：赵六
  ↓
需求验收
  ↓
HUMAN_APPROVAL：张三
  ↓
发布
  ↓
HUMAN_APPROVAL：项目 Manager
```

这里：

- 张三可以是 Requirement Owner；
- 李四可以是 Task Assignee 与 Agent Owner；
- 赵六可以负责测试结果审核；
- 王五可以在需要时承担独立 Code Review；
- 这些身份不自动继承所有 Gate 的审批权。

## 9. 项目成员约束

HUMAN_APPROVAL 的指定成员必须是当前项目中的人类成员。

指定项目角色时，该角色必须由当前项目中的至少一名人类成员承担。

不得指定：

- Agent；
- 项目外成员；
- 不存在的项目角色；
- 系统身份作为人工审批人。

如果某成员仍被 Workflow 配置为审批人，则不允许直接将其从项目中移除；应先修改相关 Workflow Gate。

如果某审批角色被移除后将导致 Workflow Gate 无可用人类审批成员，也必须先处理相关 Workflow 配置。

## 10. 责任模型

DAEP 保留以下责任关系：

| 对象 | 含义 |
|---|---|
| Requirement Owner | 需求责任 |
| Task Assignee | 任务责任 |
| Agent Owner | Agent 责任 |
| AGENT_REVIEW | Agent 产物的人类审核 |
| HUMAN_APPROVAL | Workflow 额外人工决策 |

原则：

> **责任不等于审批权，Agent 权限不等于审批权。**

Workflow 不通过 Owner / Assignee 自动推导 HUMAN_APPROVAL 审批人。

## 11. Gate 状态

建议 Gate 支持：

- `WAITING`
- `APPROVED`
- `REJECTED`
- `CANCELLED`

审核/审批记录至少保留：

- workflow_run_id
- step_id / gate_id
- task_id
- approver_member_id
- gate_type
- action
- comment / reject_reason
- created_at

历史记录不可覆盖。

## 12. 最终流程模型

```text
Workflow
  │
  ├─ Step：Agent 执行
  │       ↓
  │   Artifact
  │       ↓
  │   AGENT_REVIEW
  │       ↓
  │   Agent 对应人类成员
  │       │
  │       ├─ APPROVED → 继续
  │       └─ REJECTED → 返回修改
  │
  └─ 可选 HUMAN_APPROVAL
          ↓
      Workflow 指定项目成员/角色
          │
          ├─ APPROVED → 继续
          └─ REJECTED → 返回指定步骤
```

## 13. 最终设计原则

1. Agent 只负责执行，不负责审核自己的产物。
2. Agent 正式产物必须经过对应人类成员的 `AGENT_REVIEW`。
3. `AGENT_REVIEW` 是 Agent 交付闭环的强制 Gate。
4. Workflow 不需要为每个 Phase 强制设置额外审批人。
5. `HUMAN_APPROVAL` 只在确有独立人工决策需求时配置。
6. HUMAN_APPROVAL 的人或角色必须来自当前项目的人类成员。
7. Requirement Owner、Task Assignee、Agent Owner 不自动获得所有 HUMAN_APPROVAL 权限。
8. Gate 驳回必须保留原因，并支持回到指定执行步骤重新执行。
9. 所有 Gate 决策必须保留不可覆盖的审计记录。
10. 不建立额外的复杂审批资格继承体系。

> **DAEP 的核心模型：Agent 负责执行，人负责审核；Workflow 决定在哪些位置设置额外的人类决策 Gate。**
