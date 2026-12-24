# 内网自助注册（独立开发候选，未发布）

## 安全语义

默认不开放。注册请求只接受显示名、账号、密码；账号规范与个人资料一致（ASCII 小写字母/数字开头，2–120 字符，后续允许 . _ -；输入首尾空白去除、账号大小写归一）；显示名 1–120 字符，密码 12–256 字符，沿用 PBKDF2-SHA256，不裁剪密码。租户由服务器唯一指定且须 ACTIVE，平台角色固定 member；不自动加入任何现有项目、授权 Agent、签发或返回可用 API Token，不自动登录。注册成功后凭原密码正式登录再获取普通成员会话。账号全局唯一（与现有登录模型保持一致），大小写碰撞拒绝；申请该功能不会改变管理员原有账号治理、项目职责及审批。

## 部署参数和网络前提

`DAEP_SELF_REGISTRATION_ENABLED=false` 未开启时配置查询返回 enabled:false，注册 POST 返回 403。显式配置：

- DAEP_SELF_REGISTRATION_ENABLED=true
- DAEP_SELF_REGISTRATION_TENANT=实际活动租户ID（不接受用户输入）
- DAEP_SELF_REGISTRATION_MODE=proxy（推荐）或 direct
- DAEP_SELF_REGISTRATION_CLIENT_CIDRS=实际企业局域网/VPN的明确CIDR列表；仅允许 RFC1918 或 IPv6 ULA 子网，禁止空配置、外网网段或全网。
- DAEP_SELF_REGISTRATION_TRUSTED_PROXIES=反代到 DAEP 后端的精确连接源 IP 列表。proxy 模式必填，direct 模式必须空。不能填任意网段或通配符。

**凭证必须经 HTTPS/TLS 传输，即使在内网。** 注册页面和两个 API 使用同源 HTTPS，注册入口不允许任意来源的 CORS（不使用通配符），反向代理和应用 CORS 配置都应拒绝来自无关站点的跨源 JSON 请求。不得记录请求体、密码或 Token。

**仅在具备下列条件后由运维启用。** DAEP 无法看到 NAT 前的源地址，不能仅靠 Docker 网关、代理私网地址或任意客户端转发头证明“内网用户”。推荐专用企业内网入口，反代上对两个精确注册路径先执行企业 CIDR ACL，拒绝公网入口，并限制注册配置查询、请求速率、请求体大小和读超时。后端 API 端口通过网络/主机防火墙仅向已指定代理开放，公网不能绕过代理直连；不同公网入口不要共享该受信路径。代理必须把唯一 `X-DAEP-Client-IP` 覆盖为它实际确认的原始客户端地址，绝不保留客户端传入值；不要从任意 XFF 链推导。只有确知所有上游链路并经过独立访问控制时才使用更复杂的代理体系。

注册两个路径拒绝全部标准转发头（Forwarded、X-Real-IP、X-Forwarded-*）及 Authorization，避免 Uvicorn 提前解释来源造成绕过。因此注册专用代理路径必须剥离这些头，只覆盖上述唯一来源头；普通 API/已有登录/OIDC 代理行为不变。示意 Nginx 的专用内网 server 中两个精确 location 分别同样配置：allow 实际内网CIDR; deny all; proxy_set_header X-DAEP-Client-IP $remote_addr; 清除全部 X-Forwarded-*、Forwarded、X-Real-IP，并设置严格 body/timeout 上限。这里不是可盲拷的通用代理配置，需依据真实拓扑验证；若代理框架无法保证全部标准转发头剥离，则保持功能关闭。

direct 模式只适用于能核实 API 实际 TCP peer 就是内网客户端，**不存在反代、NAT/SNAT 或 Docker 代理隐藏公网客户端的路径**，且系统入口、防火墙仅允许配置内网段。direct 禁止自定义来源头和已知代理配置；不要把 Docker bridge 网段当作员工内网范围。

启用前分别从可见内网客户端、真实公网路径、伪造头、多来源/重复头及代理后端直连试验。任何路径不能证明来源时保持关闭。不要以本地 ASGI 模拟的客户端地址当作实际企业反代/防火墙验收。

## 服务限制与运维

注册 POST 在昂贵密码哈希之前使用 PostgreSQL 同一时钟和事务锁实施多进程共用限流，每个来源每分钟 5 次、全局每分钟 30 次（固定一分钟窗口，边界可能短时允许两个窗口额度）。包含失败的注册尝试，下一分钟可重试。限流来源以服务器已有秘密 HMAC 化，仅存短期桶，过期桶在下次有效请求时清理。单次注册请求最多 4KiB，正文读取最多10秒；不回传原始字段、密码或异常详情。成功审计仅记录创建账号ID、固定角色及系统自助注册来源类型，与成员插入同事务；无密码、Token 或 IP。普通 runtime 对限流表无 ACL；FORCE RLS 另验证服务角色。迁移、生产角色初始化及恢复脚本维护该边界。

GET /api/v1/auth/registration-config 返回 enabled；POST /api/v1/auth/register 成功201（registered=true、归一化username）。来源不合规/功能关闭403、重复账号409、请求不合法422、超过速率429、内部服务不可用503。UI 仅在当前来源可用时显示入口，错误不自动重试，成功返回登录。GET/POST 均 no-store。

## 登录兼容与测试

现有生产匿名密码登录若使用 daep_runtime 且无 tenant 上下文，FORCE RLS 会隐藏账号。本候选修复为受控内部查找，只取 ID/显示名/密码哈希、全局归一化账号匹配，保持原密码验证与 Token issuer；账户锁直至签发事务结束，禁止并发密码禁用/重置过程发出基于过时身份的 Token。原管理员账号创建接口不变，其他 Token issuer 调用不变。新限流表迁移 0089_intranet_self_registration；升级前备份数据库并完成常规升级演练。关闭功能仅需配置 false 并按部署流程重新加载，不删除现有成员；不自动撤销已创建账号。

候选验证必须覆盖真实 PG/角色隔离、并发创建、真实浏览器注册登录、既有账号治理及整套回归。公司实际入口、网络防火墙及部署验收独立核实。
