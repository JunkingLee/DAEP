# 交付预检 API（1.2.0）

`GET /api/v1/projects/{pid}/workflow-runs/{run_id}/delivery-preflight` 是工作台/地图的**只读**数据源。客户端不得据此自动交付；预检无需数据库迁移。原执行中心的 `delivery.status / can_finalize` 语义不变。

- `execution` 是所请求 Run 的执行事实及是否最新。另两轨 `task.status`、`requirement.current_status` 是当前 Task 和需求状态，不是历史 Run 完成时的快照或 QA 签字凭证。
- `reviewer_authorized` 复用现有 Task 审核资格，只代表身份层具备办理资格；项目关闭、项目角色门、材料和其他条件仍可阻止正式交付。
- `assessment: NOT_EVALUATED` 的原因是没有审核资格、旧 Run、已关闭项目或同一 Run 交付已完成。不向仅可阅读的参与者返回制品、项目门或待办对象详情。Agent 和未获项目访问权的人不能读取。
- `BLOCKED` 返回正式规则**首个**已命中的原因，不表示已经检查其余门禁。可区分本任务没有制品、制品只属于更早时间窗、最新版待审/被拒、技术或质量检查未满足、当期风险/配置门、同需求其他任务未 DONE、活跃子工作包未完成或缺制品。未能取得质量报告的 `ARTIFACT_QUALITY_UNKNOWN` 也是阻塞，不能标为质量通过。不要把所有显式依赖边当作交付门禁。
- 对有权审核者，阻塞的 `related` 可指向同需求的一项待完成 Task，或同项目且同租户的首个未交付工作包与子 Task（`task_done`、`has_artifact` 分列）。历史关联不一致时不返回标识。该字段可选，且不是待办全集。要打开授权后的工作包明细可读取 `GET /api/v1/tasks/{parent_id}/work-packages`；两次读取之间状态变化应重新核对。
- `NO_KNOWN_BLOCKER` 表示在此次一致性快照内按当前调用人评估未发现阻塞，绝非已交付。通用制品的 `TASK_VERSION_IN_RUN_WINDOW` 仅表示同一 Task 最新版本且在 Run 开始后（含开始时刻）；不能推断存在明确的 Run 外键或不可变证据回执。
- 完成常规身份认证后的查询使用 PostgreSQL 只读事务，并返回 `Cache-Control: private, no-store`；通用认证层的凭据使用/在线时间记录不属于交付业务写入。既不触发状态迁移，也不创建通知、审核、交付事件或制品。正式 POST 在现有锁/事务内按当时事实重验，保留旧错误与重复提交的同一事件回执。没有实验性旧数据合并、自动验收、流程/权限策略变更或 QA 自动签字。

以 `tests/test_workflow_delivery.py` 的真实 HTTP 流程为回归入口。项目层/Run 层无权或不存在仍按原鉴权返回 403/404，不用“未知”占位替代鉴权。
