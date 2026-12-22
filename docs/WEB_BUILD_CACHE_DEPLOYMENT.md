# Web 构建版本、缓存和部署核对

## 默认服务行为

- 同源 Web 首页、`/index.html` 和 SPA 路由返回 `Cache-Control: no-cache`；浏览器普通刷新应重新验证入口，而不是继续使用旧的 HTML。
- 只有当前 Vite 构建清单中且实际采用内容哈希文件名的 JS、CSS 等资源使用 `public, max-age=31536000, immutable`。未指纹化资源、清单外的静态文件以及缺失或损坏清单，均不使用 immutable。丢失的 JS/CSS 等资源返回 404，不以 HTML 假装成功。
- 页面底部显示浏览器已加载的入口资产文件名、独立注入的前端源码 SHA、以及 `/health` 返回的后端源码 SHA。SHA 未打标或健康检查无法取得时显示未知。只有两边都可验证且不同才提示，既不影响登录也不清理本地数据。相同源码 SHA 不保证入口产物字节相同，核对现场仍需记录资产指纹与镜像 digest。
- 长期开着的页面遇到旧懒加载文件不可用时提示先保存内容再普通刷新；不会自动刷新、重试业务动作或清除登录凭证。入口已完全无法加载的老页面不能靠自身脚本提示；可从新标签页打开同一地址，先不关闭原页。

## 同一镜像和本地部署

- 镜像流水线从干净且固定提交构建，向 Docker 传入 `DAEP_BUILD_REVISION` 的完整 SHA 和可选 `DAEP_BUILD_VERSION`。Docker 分别在 Node Web 构建和 Python API 打标阶段使用这个已确认的提交。用镜像 digest 部署并保存记录，不要仅凭分支、镜像标签或 `1.1.0-dev` 断定版本。
- 本地部署先在目标提交完成 Web 的 `npm ci` 与 `npm run build`。Bash 可用 `DAEP_WEB_BUILD_REVISION=$(git rev-parse HEAD) npm run build`（在 `web2.0/`）；PowerShell 先执行 `$env:DAEP_WEB_BUILD_REVISION = (git rev-parse HEAD).Trim()` 再执行 `npm run build`。只能对确知来自该提交的构建注入 SHA，工作区有未提交改动或不能追溯时不注入。独立 API 的版本打标按部署流水线注入并执行 `python -m app.core.build_info`；Web SHA 不从运行中的后端反填。Vite dev 模式不把开发模块标成产品构建。
- 复制整个 `web2.0/dist/`，包含 `index.html`、`assets/`、公开静态文件和供服务端缓存策略使用的 `.vite/manifest.json`。如分发 ZIP 或 PowerShell 复制，显式确认隐藏目录 `.vite` 已随包到达。不要只覆盖 index、只替换单个 JS 或覆盖一个仍在被请求的构建目录。先完成产物，再原子切换整包或镜像；多副本需避免给同一访问混发新入口和不匹配的资产。能保留前一代不可变资产时可降低旧标签页分段加载失败。

## 反向代理、现场复测和回滚

1. 反代/CDN 保留 HTML 的 revalidate 策略；不能为 `/` 或通配 SPA 路由覆盖长 TTL。确认压缩、ETag、缓存键和任何 service worker/企业缓存策略不会继续固定旧 HTML；不把所有 `/assets/` 无条件标为不可变，也不以 SPA 规则重写静态 404。
2. 用同一浏览器先访问 A，再换成 B 后普通刷新。对比实际加载的入口资产文件名、页面前后端两个 SHA、运行容器镜像 digest、以及公开请求的状态和 Cache-Control；无需复制 Token 或请求头。若只后端 SHA 更新，检查实际反代静态来源、浏览器入口和副本，不用清凭证。
3. 回滚时作为整包切回已知正确版本，不改数据库或清客户端数据来掩盖构建不一致。需要确认迁移兼容则按独立数据库回滚流程。确保 HTML 仍重新验证且可下载正确的资产。
4. 自动回归使用两个真实 Vite 构建和同一 Chromium/HTTP 地址切换；这是隔离环境，不是对某公司反代、Windows 站点或已有浏览器缓存配置的验收。
