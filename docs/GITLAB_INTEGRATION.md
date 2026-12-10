# GitLab 研发证据集成

## 能力范围

DAEP 使用 GitLab REST API 只读查询 Artifact 对应的 Commit、关联 Merge Request、Pipeline、Jobs 和 Pipeline Test Report。同步由用户在 Workflow 执行中心手动触发；普通追溯 GET 不会访问 GitLab。

外部证据只作为研发验证信息，不会自动批准 Artifact、完成 Task 或推进 Workflow。Artifact 最终审批仍由项目授权的人类审核人负责。

## 部署配置

1. 在 GitLab 创建只读 Project Access Token 或 Group Access Token，最小权限使用 `read_api`，不要授予写权限。
2. 将 Token 写入部署平台的 Secret Manager / 环境变量，例如 `DAEP_GITLAB_ACCESS_TOKEN`。不要写入 Artifact metadata、Git 仓库或浏览器。
3. 配置 `DAEP_GITLAB_ALLOWED_HOSTS`，填写允许连接的 GitLab 主机名，多个主机用逗号分隔。默认只允许 `gitlab.com`。自托管 GitLab 必须显式加入白名单。
4. 重启 DAEP API，使新的环境变量生效。
5. 以项目 Owner / Manager 身份打开 Workflow 执行中心，在 SDLC 追溯的 GitLab 研发证据连接区域填写：
   - GitLab API 地址，通常为 `https://gitlab.com/api/v4`
   - GitLab Project ID 或完整路径，例如 `group/subgroup/project`
   - Token 环境变量名，例如 `DAEP_GITLAB_ACCESS_TOKEN`（只填写变量名，不填写 Token）
6. 保存配置后，在对应 Artifact 上点击“同步 GitLab 研发证据”。

GitLab 自托管地址必须使用 HTTPS，且主机必须在白名单中。当前只允许标准 HTTPS 端口。

## 数据与安全

- 数据库只保存 GitLab 项目映射和 Token 环境变量引用，不保存 Token 明文。
- Token 只在服务端读取，并通过 `PRIVATE-TOKEN` 请求头发送；不会返回 API 响应或前端。
- 项目配置由 Owner / Manager 管理；所有读取和写入均按 Tenant / Project 范围校验。
- 每次同步生成新的证据快照，不覆盖历史快照；快照写入与 DAEP 审计事件在同一事务中完成。
- 同步失败会保留失败快照和稳定错误码，不记录上游响应中的敏感信息。
- 外部请求只使用 GET；响应体限制为 2 MB，并设置 15 秒超时。
- 同步请求以 Artifact 的 Commit SHA 为依据；Artifact 没有 Commit SHA 时不能同步。

## API

- `GET /api/v1/projects/{project_id}/gitlab-integration`：读取项目连接配置（不返回 Token）。
- `PUT /api/v1/projects/{project_id}/gitlab-integration`：Owner / Manager 更新连接配置。
- `POST /api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence/sync`：手动同步 Artifact 研发证据。
- `GET /api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence`：读取最新快照和历史记录。

## 当前边界

- 目前支持 GitLab REST API；GitHub / 其他 CI Provider 尚未接入此同步流程。
- GitLab Webhook 仍是独立的事件接收入口；本功能通过 API 主动拉取证据。
- 当前没有内置凭据托管服务；Token 由部署环境的 Secret Manager 管理。
- 还未配置真实 GitLab 凭据的环境只能运行 Mock / CI 测试，不能据此宣称已连接实际 GitLab。
