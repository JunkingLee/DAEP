# DAEP Workflow Gate 与 Agent 产物审核设计

**版本：** v1.2  
**适用分支：** `release/1.0.0-rc9`  
**状态：** 设计基线  
**数据库：** PostgreSQL 17

## 1. 设计目标

DAEP 的 Workflow 核心职责是提供通用的 Workflow 执行能力，而不是在代码中写死一套 SDLC。

用户通过 Workflow 定义自己的 SDLC，包括 Phase、Step、Agent / Human / System 执行方式、顺序、Gate、分支、回退、循环以及 Artifact 关系。

> **用户定义 Workflow，DAEP 负责执行 Workflow。**

Workflow Engine 不得假定某个 Phase 必须存在，也不得假定 Phase 或 Step 必须按照固定顺序执行。

平台只保留运行所必需的基础规则，例如 Agent 必须有明确的人类 Owner、Agent 不能审核自己的产物、正式 Agent 产物必须具备人类审核责任以及执行与决策必须可追溯；具体 SDLC 由用户配置。

---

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

Human Step 完成与 Gate 决策是两个独立状态：

- Workflow 没有配置 Gate 时，Human Step 完成后可以直接按配置进入下一路径；
- Workflow 配置了 Gate 时，Human Step 完成后进入对应 Gate 的等待状态；
- Gate 只负责控制路径，不替代 Human Step 本身的执行。

Gate 不要求必须紧邻某一种 Step，也不要求每个 Human Step 都必须配置 Gate。

---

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

### 3.3 Agent Owner 与运行时审核责任

一个 Agent 只能有一个明确的 Owner。

Agent Owner 必须是人类成员。Agent 被用于某个项目并产生正式 Artifact 时，该 Owner 必须能够作为该项目中的人类责任成员承担 Agent Review。

Agent Owner 后续发生变化时：

- 已创建的 Agent Review / Gate Instance 不回溯修改；
- 新创建的 Review Instance 使用最新 Owner；
- 历史审核记录永久保留。

---

## 4. Agent Review

### 4.1 Agent Review 是平台基础运行约束

当 Agent 产生进入正式 Workflow / Task / Artifact 生命周期的正式 Artifact 时，Workflow Engine 必须保证该 Artifact 具备明确的人类审核责任。

Agent Review 是 Agent 正式产物的完成条件之一，但不要求用户在 Workflow 画布中额外拖拽一个固定的“Agent Review”节点。

推荐运行模型：

~~~text
Agent Step
    ↓
Agent Execution
    ↓
正式 Artifact
    ↓
Agent Review
    ↓
Step 完成
~~~

Workflow Engine 可以在 Agent Execution 产生正式 Artifact 后自动创建对应的 Review Instance / Gate Instance，或者在运行时验证该审核条件已经存在。

无论采用哪一种实现，用户都不能通过删除、跳过、修改为 Agent 决策等方式绕过 Agent Review。

### 4.2 哪些 Artifact 必须进入 Agent Review

默认需要 Agent Review 的范围是：

- 作为 Workflow / Task 正式输出的 Artifact；
- 被后续 Step、Gate 或 Task 明确引用的正式 Artifact；
- 被 Artifact Registry 登记为正式交付物的 Artifact；
- 作为 Workflow 完成条件的 Artifact。

以下对象默认不构成强制 Agent Review：

- Agent 临时日志；
- 运行元数据；
- 调试信息；
- 未进入 Task / Workflow 生命周期的临时文件；
- 明确标记为草稿且未被后续正式流程引用的中间结果。

如果某类中间结果需要成为正式交付物，应由 Workflow / Artifact 配置明确纳入正式 Artifact 生命周期，而不是由代码根据文件类型猜测。

### 4.3 Reviewer 解析规则

Agent Review 使用确定性的责任解析规则：

1. Agent 必须存在唯一 Owner；
2. Owner 必须是当前项目的人类成员；
3. Agent 产生的正式 Artifact 默认由该 Owner 承担审核责任；
4. 如 Workflow 明确配置了替代 reviewer，才允许使用替代 reviewer；
5. Review Instance / Gate Instance 创建时保存实际 reviewer 快照；
6. Owner 后续变化不影响已经创建的审核实例；
7. Agent 不得审核自己产生的 Artifact。

不建立自动“任意项目成员代审”的兜底规则。

### 4.4 Agent Review 驳回

审核驳回后：

1. 当前 Artifact Revision 保留；
2. 当前 Review / Gate 记录保留；
3. Workflow 按配置的回退路径进入修改 / 执行 Step；
4. 重新执行产生新的 Artifact Revision；
5. 新 Revision 创建新的 Review Instance；
6. 新一轮审核通过后，Workflow 才能继续。

回退目标不由 DAEP 固定写死。

---

## 5. Human Step 与 Gate

人工决策属于 Workflow 中明确配置的 Human Step，而不是脱离业务流程的独立审批节点。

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
      赵六执行
         ↓
        Gate
         ├── APPROVED → 下一 Step
         └── REJECTED → Workflow 指定回退 Step
~~~

这里：

- Code Review 是 Human Step；
- 赵六是 Human Step 执行人；
- Gate 负责控制流程路径；
- 是否配置 Gate 由 Workflow 决定。

测试验收、业务确认、发布批准等同样可以由用户配置为 Human Step。

因此不建立独立的 `HUMAN_APPROVAL` 业务类型。

---

## 6. Human Step Actor 与 Gate Approver

Human Step 执行人与 Gate 决策人概念上分离，但不建立复杂审批体系。

### 6.1 Step Actor

`step_actors` 表示负责执行 Human Step 的项目人类成员。

### 6.2 Gate Approver

`gate_approvers` 表示负责作出 Gate 决策的项目人类成员。

默认允许两者配置为同一人，但不得依赖隐式推导。

例如：

~~~text
Code Review Step
  └── step_actor: 赵六

Gate
  └── gate_approver: 赵六
~~~

也可以配置为：

~~~text
Code Review Step
  └── step_actor: 赵六

Gate
  └── gate_approver: 李四
~~~

当前阶段不实现复杂的多人审批模式，不引入 `ANY` / `ALL` / `QUORUM` 等聚合规则，也不建立复杂的角色继承或审批资格继承体系。

如果一个 Gate 配置多个决策人，当前最小语义仍要求 Workflow 明确规定完成条件；在没有形成明确聚合规范前，不以“默认任一人同意”或“默认全部同意”解释。

### 6.3 Human Step 自审

Human Step 执行人是否可以同时作为 Gate 决策人，由 Workflow 显式配置决定。

平台当前不额外强制“执行人和决策人必须不同”的双人分离规则。

如果未来业务要求强制双人分离，应作为独立的平台基础规则明确设计，而不是隐含在当前责任模型中。

---

## 7. Workflow 不写死 SDLC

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

---

## 8. Workflow Definition 与 Workflow Runtime

这是运行时设计的核心边界。

### 8.1 Workflow Definition

Workflow Definition 是用户可编辑的 Workflow 配置，包括：

- Phase；
- Step；
- Step 类型；
- Agent / Human / System 执行方式；
- Step Actor；
- Gate；
- Gate Approver；
- 通过路径；
- 驳回路径；
- 分支；
- 循环；
- Artifact 关系；
- 返工配置。

Definition 可以产生多个版本。

### 8.2 Workflow Version

Workflow Definition 每次产生可运行配置时形成一个明确版本。

例如：

~~~text
Workflow v11
Workflow v12
Workflow v13
~~~

正在运行的 Workflow Run 必须绑定启动时的 Workflow Version。

Workflow Definition 更新为新版本后：

- 新建 Run 使用新版本；
- 已运行的 Run 不自动切换版本；
- 历史 Run 可以准确还原其运行时配置。

### 8.3 Workflow Run

Workflow Run 是一次实际运行实例。

推荐关系：

~~~text
Workflow Definition
        ↓
   Workflow Version
        ↓
    Workflow Run
        ↓
 ┌──────┴────────┐
Step Instance   Gate Instance
        ↓            ↓
Execution      Decision Record
        ↓
Artifact Revision
~~~

Workflow Run 创建时，应保存本次运行所需的配置快照或可稳定还原快照，包括至少：

- workflow_version；
- Step 配置快照；
- Gate 配置快照；
- Step Actor 快照；
- Gate Approver 快照；
- Agent Owner / Reviewer 快照；
- 通过路径；
- 驳回路径；
- 当前 rework round。

运行时不得依赖后来变化的 Workflow Definition 来解释历史执行。

---

## 9. Runtime Instance 模型

### 9.1 Step Instance

每次进入一个 Workflow Step，都创建一个 Step Instance。

同一个 Step 因为回退、循环或重新执行再次进入时，应创建新的 Step Instance，而不是覆盖历史实例。

Step Instance 至少关联：

- workflow_run_id；
- workflow_step_id；
- workflow_version；
- attempt / rework_round；
- actor snapshot；
- status；
- started_at；
- completed_at。

### 9.2 Gate Instance

每次运行进入一个 Gate，都创建独立的 Gate Instance。

Gate Instance 保存：

- workflow_run_id；
- gate_id；
- workflow_version；
- gate configuration snapshot；
- approver snapshot；
- previous state；
- current state；
- rework_round；
- created_at；
- resolved_at。

Gate Instance 创建后，审批人快照不因项目成员或 Workflow 配置变化而自动改变。

### 9.3 Decision Record

Decision Record 是不可变的 Gate 决策记录。

至少记录：

- gate_instance_id；
- workflow_run_id；
- step_instance_id；
- member_id；
- action；
- comment；
- reject_reason；
- cancel_reason；
- previous_state；
- new_state；
- decision_source；
- idempotency_key；
- created_at。

历史 Decision Record 不覆盖、不删除。

---

## 10. Gate 状态机

Gate 支持以下状态：

- WAITING
- APPROVED
- REJECTED
- CANCELLED

最小状态转换规则：

| 当前状态 | 目标状态 | 必要条件 |
|---|---|---|
| WAITING | APPROVED | 所需执行结果和当前 Gate 配置要求满足，并由合法决策人提交通过 |
| WAITING | REJECTED | 合法决策人提交驳回，且 reject_reason 非空 |
| WAITING | CANCELLED | Run / Task / Gate 被合法取消，且 cancel_reason 非空 |
| REJECTED | WAITING | Workflow 创建新的返工轮次和新的待审对象 |
| APPROVED | CANCELLED | 仅在 Run 整体取消或明确撤销场景下允许 |
| CANCELLED | — | 终态，不重新打开 |

补充规则：

- REJECTED 不能通过重复提交旧决策直接恢复；
- 返工必须产生新的 Step Instance / Gate Instance；
- APPROVED 不允许普通用户直接撤销；
- CANCELLED 不自动恢复；
- 同一个 Gate 决策必须支持幂等；
- 并发决策时只能有一个合法状态转换成功；
- 一个合法驳回使当前 Gate 进入 REJECTED，其他尚未提交的当前轮次决策失效；
- 已写入的历史 Decision Record 永久保留。

### 10.1 决策幂等与并发

Gate 决策必须具备幂等键。

同一个 idempotency_key 重复提交时，不产生重复决策。

多个并发决策同时作用于同一个 Gate Instance 时：

1. 数据库事务锁定或使用等价并发控制；
2. 只有第一个满足状态转换条件的决策能够改变状态；
3. 后续请求读取已经变化的状态并返回幂等 / 状态冲突结果；
4. 不允许出现两个最终状态同时生效。

---

## 11. 多 Agent、多 Artifact 的完成条件

当前采用最小、确定性的聚合规则：

> **一个 Step 中所有有效 Agent Execution 必须成功，且所有必要的正式 Artifact 均通过对应的 Agent Review，该 Step 才能继续。**

其中：

- 已取消的 Execution 不参与完成统计；
- 已被新 Attempt 替代的旧 Execution 不参与当前 Attempt 的完成统计，但历史保留；
- Worker 失败且没有形成完整正式 Artifact 时，当前 Execution 不视为成功；
- 已产生的 Artifact Revision 仍保留并按失败 / 驳回规则处理；
- 如果该 Agent Step 按 Workflow 定义不要求正式 Artifact，则以 Execution 成功作为完成条件；
- 是否存在 Artifact、哪些 Artifact 属于“必要 Artifact”，必须由 Workflow / Step 配置确定，不由代码猜测。

当前不实现：

- ANY；
- ALL / 部分集合自定义；
- QUORUM；
- 任意复杂 Artifact 聚合表达式。

后续如需要复杂聚合，必须增加明确的 `aggregation_policy` 设计后再实现。

---

## 12. Artifact Revision 与返工

Artifact 不因驳回而覆盖原版本。

推荐模型：

~~~text
Artifact
  ├── Revision 1 → REJECTED
  ├── Revision 2 → REJECTED
  └── Revision 3 → APPROVED
~~~

每次重新执行产生新的 Artifact Revision，并与：

- workflow_run；
- step_instance；
- execution；
- review instance；
- rework round

建立关系。

### 12.1 驳回后的最小运行规则

~~~text
Gate REJECTED
      ↓
创建新的 Rework Round
      ↓
进入 Workflow 配置的 target step
      ↓
创建新的 Step Instance
      ↓
新的 Execution
      ↓
新的 Artifact Revision
      ↓
新的 Agent Review / Gate Instance
~~~

旧 Step Instance、旧 Gate Instance、旧 Artifact Revision 不删除。

### 12.2 返工上限

当前不建立复杂的通用 `rework_policy` 表达式。

如果 Workflow 配置了最大返工次数，则 Runtime 至少需要记录：

- target_step；
- max_attempts；
- preserve_history；
- artifact_relation；
- on_limit_exceeded。

其中 `on_limit_exceeded` 必须是 Workflow 明确配置的行为。

未配置返工上限时，不由平台自行添加固定限制。

---

## 13. Human Step 是否必须有 Gate

Human Step 和 Gate 是两个独立概念。

~~~text
Human Step
   ↓
完成
   ├── 无 Gate → 按 Workflow 直接进入下一路径
   │
   └── 有 Gate → Gate WAITING
                    ↓
               APPROVED / REJECTED
~~~

因此：

- 不是每个 Human Step 都必须有 Gate；
- Human Step 可以独立完成；
- Gate 不要求必须紧跟某一种 Step；
- Gate 是否存在、位于哪里、通过后去哪里，由 Workflow Definition 决定；
- 多个 Step 是否汇聚到一个 Gate，由 Workflow Definition 决定。

---

## 14. 平台基础规则与 Workflow 规则

### 平台基础规则

- Agent 有明确的人类 Owner；
- Agent 不得审核自己的产物；
- Agent 正式产物必须具备明确的人类审核责任；
- Agent Review 不得被 Workflow 配置绕过；
- 审核与决策结果可审计；
- Gate 状态转换必须符合状态机；
- Gate 决策必须支持幂等与并发控制；
- 已启动 Run 使用其 Workflow Version / Runtime Snapshot；
- 驳回后可以重新执行；
- Runtime 能够正确执行用户定义的路径。

### 用户 Workflow 规则

- 哪些 Phase 存在；
- 哪些 Step 存在；
- Step 顺序；
- 哪些 Step 使用 Agent；
- 哪些 Step 使用人；
- Step Actor；
- Gate Approver；
- 哪些位置设置 Gate；
- Gate 通过后去哪里；
- Gate 驳回后回哪里；
- 是否存在 Code Review、测试验收、发布批准等 Human Step；
- Artifact 是否属于正式生命周期；
- 哪些 Artifact 是必要 Artifact；
- 是否允许返工以及返工路径；
- 是否配置返工上限。

> **平台保证 Workflow 能运行，用户决定 Workflow 应该怎样运行。**

---

## 15. 项目成员与运行时快照

Workflow 中配置的人类执行人 / 审核人应来自当前项目的人类成员。

不得把 Agent 本身作为 Human Step 的执行人或审核人。

### 15.1 配置时校验

Workflow 保存时：

- 固定成员必须是当前项目人类成员；
- Gate Approver 必须是当前项目人类成员；
- Agent Owner 必须能够承担对应项目中的 Agent Review；
- 无效成员引用不得保存为新的可运行版本。

### 15.2 成员变化

需要区分三种情况：

1. Workflow Definition 中的成员引用；
2. 已启动 Run 中的成员快照；
3. 已完成历史决策中的成员记录。

规则：

- 已完成历史决策永久保留；
- 已创建的 Gate Instance 使用审批人快照；
- 新建 Gate Instance 使用最新成员关系；
- 配置中的固定成员和角色在保存时校验；
- 正在等待且唯一审批人已经失效时，Gate 进入异常处理状态；
- 不自动放宽为任意项目成员审批；
- 不通过隐式继承规则自动寻找替代人。

---

## 16. 权限边界

不建立复杂审批资格继承体系，但需要区分以下最小权限边界：

| 权限 | 含义 |
|---|---|
| Workflow Configuration | 创建 / 修改 / 发布 Workflow Definition |
| Human Step Execution | 执行被分配的 Human Step |
| Gate Decision | 对指定 Gate 作出决策 |
| Run Management | 启动、查看、取消 Workflow Run |
| Exception Recovery | 处理审批人失效、返工超限等运行异常 |

Workflow Configuration 权限不自动意味着拥有所有 Gate Decision 权限。

Gate Decision 权限也不自动意味着拥有 Workflow Configuration 权限。

具体权限对象由项目权限模型决定。

---

## 17. Agent Owner、Human Step 与责任关系

当前责任模型保持简单：

| 对象 | 含义 |
|---|---|
| Requirement Owner | 需求责任 |
| Task Assignee | 任务责任 |
| Agent Owner | Agent 责任 |
| Agent Review | Agent 产物的人类审核 |
| Human Step | Workflow 配置的人类执行步骤 |
| Gate | Workflow 路径控制 |

这些关系不互相自动继承。

特别是：

- Requirement Owner 不自动成为 Gate Approver；
- Task Assignee 不自动成为 Gate Approver；
- Agent Owner 不自动成为所有 Human Step Actor；
- Human Step Actor 不自动成为其他 Gate Approver。

只有 Workflow Definition 明确配置的关系才在运行时生效。

---

## 18. 审计字段

Workflow Runtime 的关键状态变化应至少保留：

- workflow_run_id；
- workflow_version；
- step_instance_id；
- gate_instance_id；
- task_id；
- member_id；
- approver_role_snapshot（如使用角色）；
- action；
- previous_state；
- new_state；
- artifact_version_ids；
- rework_round；
- decision_source；
- idempotency_key；
- comment；
- reject_reason；
- cancel_reason；
- created_at；
- resolved_at。

字段语义：

- `comment`：可选的补充意见；
- `reject_reason`：驳回原因，REJECTED 时必须非空；
- `cancel_reason`：取消原因，CANCELLED 时必须非空。

审计记录只追加，不覆盖历史状态。

---

## 19. 完整 Workflow 示例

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
Gate（赵六）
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
Gate（周八）
  ├── APPROVED → 下一配置步骤
  └── REJECTED → Workflow 指定测试 / 修复步骤
~~~

在这个示例中：

- Phase、Step、Agent、Human Step、Gate 及其顺序均属于 Workflow Definition；
- Agent Review 是平台运行约束，不依赖用户额外拖拽固定审批节点；
- Code Review 和测试验收是 Human Step；
- Gate 决定通过 / 驳回路径；
- 每次运行使用启动时的 Workflow Version；
- 驳回后创建新的 Step Instance、Artifact Revision 和对应 Review Instance；
- 所有历史执行和决策均保留。

---

## 20. 评审意见采纳边界

本版本吸收评审文档中对运行时闭环有价值的建议，但保持 DAEP 的核心设计收敛。

### 20.1 本版本采纳

1. Workflow Definition 与 Workflow Run 分离；
2. Workflow Version 与运行时配置快照；
3. Step Instance；
4. Gate Instance；
5. Decision Record；
6. Gate 状态转换与并发 / 幂等规则；
7. Agent Review 的不可绕过约束；
8. Human Step Actor 与 Gate Approver 概念分离；
9. Artifact Revision 与返工关系；
10. 多 Agent / 多 Artifact 的最小完成条件；
11. 项目成员变化与运行时快照边界；
12. 配置权限与运行时决策权限分离；
13. 完整审计字段。

### 20.2 本版本采用简化方案

- Agent Review 是平台基础完成条件，但不强制成为用户可编辑的独立 Workflow 节点；
- Human Step 可以没有 Gate；
- Step Actor 与 Gate Approver 可以相同，但必须通过 Workflow 明确配置；
- Agent Owner 默认承担其 Agent 正式 Artifact 的 Review 责任；
- 替代 reviewer 只能来自 Workflow 明确配置，不自动寻找任意成员；
- 多 Agent / 多 Artifact 当前采用确定性的全部有效执行成功 + 全部必要 Artifact 通过规则；
- 返工只保留最小的 target / attempts / history / artifact relation / limit 行为模型。

### 20.3 本版本明确不采纳

当前不实现：

- `ANY` / `ALL` / `QUORUM` 等复杂审批聚合模式；
- 复杂 Approval Policy / Approver Eligibility 继承体系；
- 独立 `HUMAN_APPROVAL` 业务类型；
- Phase 默认审批人；
- 每个 Human Step 强制绑定 Gate；
- 自动替代审批人；
- 固定 Code Review / Test Accept / Release Approval 等 SDLC 规则；
- 复杂通用 `rework_policy` 表达式；
- 通过 Agent 名称、类型或 Owner 推断业务阶段。

---

## 21. 当前设计与后续实现边界

v1.2 作为后续数据库、API、Workflow UI 和 Workflow Execution Center 的设计基线。

后续实现应优先围绕以下运行链路展开：

~~~text
Workflow Definition
        ↓
Workflow Version
        ↓
Workflow Run
        ↓
Step Instance
        ↓
Agent / Human / System Execution
        ↓
Artifact / Artifact Revision
        ↓
Agent Review（如适用）
        ↓
Gate Instance（如配置）
        ↓
Decision Record
        ↓
下一 Step / 回退 / 分支 / 循环
~~~

Workflow Execution Center 应能够展示这条实际运行链路，而不是只展示静态 Workflow Definition。

至少应能够回答：

- 当前 Run 使用哪个 Workflow Version；
- 当前正在执行哪个 Step Instance；
- 谁在执行；
- 使用了哪个 Agent；
- Agent Owner 是谁；
- 产生了哪个 Artifact Revision；
- 是否已经完成 Agent Review；
- 当前是否等待 Human Step；
- 当前 Gate 是什么状态；
- 谁可以决策；
- 已经发生了哪些决策；
- 如果驳回，将回到哪个配置 Step；
- 当前是第几轮返工；
- 历史 Run 如何还原当时的配置。

---

## 22. 最终设计原则

1. **用户定义 SDLC，DAEP 负责执行。**
2. **代码不得写死固定的 SDLC Phase、Step 或顺序。**
3. **Agent 永远归属于具体个人。**
4. **Agent 不固定绑定某个 Phase 或 Workflow。**
5. **Agent 正式产物必须有明确的人类审核责任。**
6. **Agent 不得审核自己的产物。**
7. **Agent Review 是正式 Agent 产物的不可绕过运行约束。**
8. **Code Review、测试验收、业务确认、发布批准等属于用户配置的 Human Step，而不是独立审批体系。**
9. **Human Step 执行人与 Gate 决策人概念分离，具体关系由 Workflow 配置。**
10. **Gate 只负责控制 Workflow 是否继续、回退或进入其他路径。**
11. **Gate 的具体位置、通过路径、驳回路径由 Workflow 配置决定。**
12. **Workflow Definition 与 Workflow Run 分离。**
13. **Workflow Run 使用启动时的 Workflow Version 和运行时快照。**
14. **每次重新进入 Step 都产生新的 Step Instance，历史执行不可覆盖。**
15. **Gate 使用明确状态机、不可变 Decision Record 和幂等 / 并发控制。**
16. **Artifact 使用 Revision 表达返工，不覆盖历史产物。**
17. **多 Agent / 多 Artifact 当前采用确定性的最小聚合规则，不引入复杂审批聚合模式。**
18. **人类执行人 / 审核人必须属于当前项目的人类成员。**
19. **配置权限与运行时决策权限分离。**
20. **所有执行与决策保留可追溯审计记录。**

> **DAEP 的核心模型：用户定义 Workflow，Agent 负责执行，人负责承担对应的人类责任，Gate 负责控制流程路径，Workflow Engine 按配置运行；运行中的 Workflow 以版本和实例快照保证历史行为稳定、可审计、可重放。**
