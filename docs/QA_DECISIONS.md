# 工作台里的需求 QA 与制品审核（1.2.0）

同一个人可能既是任务负责人，又有资格审核某个制品。前者跟踪任务，后者只办理一个版本。技术审核通过、任务正式交付、需求 QA 验收是三个事实，不能互相替代。

## 找到一笔需求验收

- `GET /api/v1/projects/{pid}/qa-decisions?limit=40&offset=0`：仅供通过项目访问检查的人类平台管理员、项目 owner/manager/reviewer 使用。普通成员仅有 tester 职能不够；Agent 不能代签。此授权不同于特定制品的 Agent 所有者审核权。
- 列表返回 `items / has_more / next_offset`；按需求分页后只展示待办或已办，所以某一页可能为空但还有下一页。沿服务端偏移继续，不把部分失败或空的中间页当作“没有待办”。
- `GET /api/v1/projects/{pid}/qa-decisions/{rid}` 核对当前事项；追加 `?event_id={id}` 才是固定的原决定。错项目、错需求或找不到原决定时不得回退到最近一次决定。返回 `PENDING`（可进一步核对）、`DECIDED`（已有决定）、`NOT_READY` 或 `READ_ONLY`。上次驳回可作为历史留痕，并不证明重做后的证据已获验收。不要用更新时间猜等待时长。
- 从事项打开 `GET /api/v1/requirements/{rid}/acceptance-report` 核对当前 AC、任务、制品和阻塞。只有显式提交原 `POST /api/v1/requirements/{rid}/acceptance` 才会办理；通过须逐项确认全部当前 AC，并满足原交付、质量和风险规则。驳回不改写原制品或任务签收记录。建议试测时由不同有权人员分别做技术审核和 QA；系统不新增强制双人规则。

## 办理一笔制品技术审核

`GET /api/v1/projects/{pid}/artifact-decisions` 返回本租户、本人有权办理的版本；项目人类审核人或该制品提交 Agent 的人类所有者按原权限办理。精确入口 `GET /api/v1/projects/{pid}/tasks/{tid}/artifact-decisions/{version_id}` 返回版本、记录的 Run、状态和 `can_review`；已审或失效事项不换成最新版本。只读队列与详情均不触发审批。

从该入口批准或驳回时，原 `POST /api/v1/artifact-versions/{version_id}/review` 额外收到 `review_context`，包含 `project_id, task_id, artifact_version_id, run_id` 四键。仅真正无 Run 时最后一键可显式为 null。服务端在同一任务行锁下复核；若期间已换 Run、版本不符或不可办理，拒绝旧操作。普通旧入口不传此字段，沿用原契约。409 或断连后查看原事项，不自动重发。

回归入口：`tests/test_requirement_data_e2e.py`、`tests/test_artifact_decisions.py`、`tests/test_pinned_artifact_decisions.py`。本说明不是公司部署、现场账号或真实业务验收证明。
