# 版本化需求验收：内部试用操作与边界

仅在测试环境、单一新试用需求启用；旧需求和审批角色不迁移。一个需求对应一个明确绑定已发布 Workflow 版本的 Task，不含工作包。Run 完成后仍须经原来的任务交付确认，不会自动使需求验收。

## 验收流程

1. 检出已批准的规格提交，从版本化规格生成试用清单。项目 Owner/Manager 或现有平台管理员调用 `POST /api/v1/requirements/{rid}/acceptance-baseline`，提供 `repository`（owner/name）、`commit_sha`（完整 Git SHA）、`path`、`blob_sha256`（规格实际字节的 SHA-256）和带稳定 `id`、核验说明 `text`、要求来源 `evidence_kind`（`DEVICE` 或 `SIMULATION`）的 `criteria`。这是受信操作员导入，不是 DAEP 在线获取或证明仓库与哈希，用已确认的 Git 引用，不复制整份规格；正式接入 CI 之前由操作员从批准的同一来源生成和核验清单。旧文字条款不是此路径的签收依据。
2. 在同一任务和 Run 上交付。提交工件时在已有 `metadata` 带实际制品字节的 `artifact_sha256`，可加 `workflow_run_id`，随后按原流程审批工件并确认任务交付。服务器按发布版本、最新 Run、任务、产物版本和交付审计绑定，不能用一个 HTTP 测试报告替代制品身份。
3. 有既有验收权限的成员查询 `GET /api/v1/requirements/{rid}/acceptance-report`，在取得候选快照后向 `POST /api/v1/requirements/{rid}/acceptance-evidence` 提交当前 `snapshot_sha256`，以及 `evidence` 数组。每项为 `criterion_id`、`kind`、`result`（`PASS` 或 `FAIL`）、`uri`（可查看的 HTTPS 报告）、`sha256`（报告实际字节的摘要）及 `environment`（目标设备/固件或模拟环境标识）。每次是完整清单，可追加新一版，不能修改已记录版。现场必须以同一制品实际验证；`DEVICE` 不接受 `SIMULATION`。DAEP 校验归属、当前快照及所需类型/状态，记录谁导入；它不联网读取证据，也无法自动证明手工标注的设备是真机。
4. 验收人在 **项目 → 工作与看板 → 需求列表与验收 → 查看验收报告**，核对锁定规格、Run、制品摘要、逐条证据；逐条勾选后签收。已启用的需求不能再用旧数字条款提交。换版、证据不足或当前快照不同会阻断。重复提交同一决定只返回原记录；已签收需求不能替换规格、增加任务、重启或提交新产物，后续交付另开需求，已有签收不作为新制品的批准。
5. 审计：报告返回当前签收与最近决策事件；按 `GET /api/v1/requirements/{rid}/acceptance-receipts/{event_id}` 读取固定快照（历史不会覆盖）。不要把旁路 API 或直接 SQL 写入视为受支持的业务操作。

## 上试用之前

- 固定候选镜像 SHA，先演练容器/迁移和 PostgreSQL 备份恢复；以管理员、QA Reviewer、普通成员、两个本地 Agent 在公司隔离现场各走对应流程。单独验证一条必需真机证据用相同制品通过，并验证其模拟结果不能替代真机；没有设备就记 BLOCKED。
- 确定试用负责人、值班与告警联系、权限撤销、接入/退出标准，监视 readiness、5xx、数据库、队列、磁盘和备份新鲜度。保留异常案例、日志和验收事件，不把 GitHub Actions 当现场验收。
- 本迁移新增 append-only 表，不修改/回填旧需求；正常运维只做前向升级。**一旦启用版本化需求，不要直接部署不知道版本化门禁的旧代码**：会退回老验收入参。暂停受影响写入和路由，由负责人员从核验过的隔离备份恢复或推进兼容修复，不盲降迁移或丢弃签收记录。
