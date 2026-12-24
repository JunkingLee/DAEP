# DAEP 1.1：项目成员角色与审批

适用于采用此变更的 DAEP 1.1 构建。RC9 的规则见 [RC9 权限矩阵](RC9_AUTHORIZATION_MATRIX.md)。项目角色、账号角色、Workflow 审批和任务/Agent 明确授权分别限定实际权限。工作职能仅身份说明，不参与权限、审批和任务筛选；例如 QA 的 tester 职能不等于 Reviewer。

## 权限矩阵

| 当前身份 | 为本人申请 Member↔Reviewer | 即时修改其他 Member/Reviewer、任命 Manager | 独立审批普通成员本人申请 | 历史/特权申请、撤销 Manager 或授予 Owner |
|---|---|---|---|---|
| Member / Reviewer | 可以，不立即生效；不能自审或申请 Manager | 不可以 | 不可以 | 不可以 |
| 项目 Manager | 不自改、不自助提权 | 可以，限本项目的其他 Member/Reviewer；也可新加入时任命 Manager，填写原因 | 可以，仅限其他成员的本人普通角色申请 | 不能直接修改/移除另一位 Manager 或 Owner；不能任命 Owner；不能批准旧式或特权申请 |
| 项目 Owner | 不自改；承担项目管理职责 | 可以 | 可以，非申请人 | 可按原规则处理历史、特权申请及 Manager 撤权；Owner 授予须走原平台归属流程 |
| 有权限的平台管理员 | 不使用自助提权 | 可以，遵循原平台范围和成员租户校验 | 可以，非申请人 | 保留原平台治理权限；同样不自审 |
| Agent / Worker | 不可以 | 不可以 | 不可以 | 不可以 |

一个 Owner 可以同时承担管理职责；项目不要求另外设置 Manager，也不把同一项目的两个角色叠加在同一个成员行上。Manager 任命同级是可传递授权；不需要委派这项能力的人，不应被授予 Manager。发布版 Gate、传统 Workflow 和任务/需求验收仍按各自现有规则运行，不使用本表替换。

## Web 操作

1. **直接授权：**「项目 → 管理成员」，在其他 Member/Reviewer 行点「修改角色」，选择目标角色和原因，点「确认修改角色」。要任命新成员，在「添加项目成员」选择 Manager 并填「任命原因」。刷新查看项目角色；无需再点批准。审计记录操作者、成员、前后角色和原因，不产生审批单。
2. **本人申请：**例如账号只有 Member+tester，在「项目 → 项目成员」点「申请本人角色变更」，填写原因并提交 Reviewer 申请。申请历史显示待审；批准前 仍为 Member，tester 职能不变。
3. **独立处理：**由另一位 Manager、Owner 或有权限的平台管理员登录「治理与门禁 → 角色变更审批」，核对申请对象/原因后批准或拒绝。拒绝不改角色；批准后申请者刷新页面确认角色和本人历史。
4. **旧审批/特殊权限：**历史 PENDING 不自动通过，不被新直接授权覆盖。旧式申请和 Manager 撤权仍由非申请人的 Owner 或有权限的平台管理员处理。唯一 Owner 需要处理自己提交的旧申请时，由非申请人的平台管理员独立处理。删除成员仍按既有规则取消相关申请；即使重加，已取消记录也不会复活。

## API 与 MCP

以下示例省略认证头，均要求有效的人类 Member 身份和对应项目权限。Web 的入项任命表单要求填写原因；REST 强制 Manager 新任命同级时传原因，既有 Owner/平台管理员入项调用仍可省略该字段。已有成员的直接角色修改始终要求原因。

| 业务 | API / 示例 |
|---|---|
| 直接修改或任命 | `PATCH /api/v1/projects/{project_id}/members/{member_id}/role`，如 `{"expected_role":"member","new_role":"manager","reason":"由交付负责人接管项目管理"}` |
| 新成员任命 Manager | `POST /api/v1/projects/{project_id}/members`，如 `{"member_id":"…","role":"manager","work_function":"tester","reason":"任命项目现场负责人"}` |
| 本人提交／查询 | `POST /api/v1/projects/{project_id}/role-change-requests/self`，如 `{"new_role":"reviewer","reason":"负责项目 QA 验收"}`；`GET` 同地址看本人历史；服务器固定目标为自己，不接受 member_id |
| 独立决定 | `POST /api/v1/projects/{project_id}/approvals/{approval_id}/decision`，如 `{"decision":"APPROVE","reason":"职责与申请一致"}` |
| 审计 | `GET /api/v1/projects/{project_id}/audit`，查 `project.role_change.assigned`、`project.member.role_set` 以及申请/决定事件 |

新普通角色变更不再通过旧通用「他人申请」入口；旧记录与既有审批路径可查。角色不匹配、该成员已经有待审单、重复决定、已取消或最后一个被传统 Workflow 配置依赖的审核角色改变都会明确拒绝，不覆盖现有角色。项目管理权限不能跨项目/租户使用；关闭项目仍只读。

MCP 已有 `request_project_role_change`（旧式/特权申请）、`list_project_approvals`、`decide_project_approval` 和审计工具，但不会因调用工具而获得人员权限。**直接授权、入项任命和本人申请新入口未新增 MCP 封装**，请走 Web 或相应的 Member REST；Agent/Worker 无项目治理权限。

## 回归清单（测试环境）

- 现有成员：Manager 为他人 Member→Reviewer、再任命 Manager，即时生效且仅一条对应审计；新成员入项也能任命 Manager，审计有原因。
- 本人申请：QA 的角色在 PENDING 时不变；另一位 Manager 独立批准后刷新可见；Requester、自助提权、授予 Owner、跨项目授予或撤销同级均被拒绝。
- 并发和历史：重复申请只产生一单；旧成员接口不覆盖并发授权；旧式待审留原权限；移出/重加不会复活已取消申请；最后一位被配置为审核角色的成员不能直接或通过申请被降级。
- 仓库回归入口：`tests/test_api_projects.py`（API/PostgreSQL/并发）和 `tests/test_requirement_data_e2e.py`（Chromium、Vite 构建和隔离 DAEP API）。这些测试不代替公司现场验收。
