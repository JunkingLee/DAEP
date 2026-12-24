# 工作职责与实际授权（DAEP 1.2.0-dev）

`work_function` 仅为成员身份/分工说明（开发、测试、产品、架构、其他），不参与操作资格、任务派发/筛选、Agent授权、流程或验收审批。修改职责不隐式升降角色、不撤销/授予 Grant、不改变 Task、Run、制品或验收结论；成员职责修改记录前后值和不变的项目角色。项目角色的真实变更仍走原有治理流程。

| 操作 | 保留的授权 |
| --- | --- |
| 正式需求与 Task 规划 | 通过项目/租户/开放项目检查，平台管理员或项目 Owner / Manager。普通 Member 和 Reviewer 不因产品职责获得规划权。 |
| 原始需求分析提交 | 原有项目成员或具备当前项目激活绑定/对应认领授权的 Agent；不因职责标签扩大或减少范围。 |
| 分析批准 / 驳回 / 退回 | 平台管理员、项目 Owner / Manager / Reviewer；普通 product Member 不能代审。 |
| 任务执行 / 交付 | 原有任务归属/显式 Agent grant、实际任务级审核授权及技术/发布门禁；Agent Owner 的特定制品审核能力不等于独立 QA。 |
| 独立需求 QA | 原有平台管理员、项目 Owner / Manager / Reviewer，仍执行原证据与验收条件。 |
| 推荐 Agent | 独立登记的 capability、protocol、online/available 状态；职责标签不推导能力。 |

## 历史项目门禁

新/编辑 `PUT /api/v1/projects/{pid}/gates/{gate_key}` 的 `required_roles` 只接受真实项目角色 `owner|manager|reviewer|member`；旧没有角色条件且无其他变化的合法空列表维持原义。工作职责或其他未知值返回 422 `INVALID_GATE_REQUIRED_ROLES`。不把角色条件替代其他项目证据或发布检查。

历史自定义 gate 的原配置保留，不自动映射 tester→reviewer 或 product→manager，也不剔除非法项让门禁空白。一旦启用、适用当前阶段、包含非法角色（含混合列表），在原位置阻断（409 `INVALID_GATE_REQUIRED_ROLES`，返回 gate_key），发布交付预检返回 `GATE_CONFIGURATION_REQUIRED`。平台管理员也不能以旧无效配置自动放行；非适用及已禁用门禁维持原作用域。

项目 Owner/Manager 或平台管理员必须在既有权限内显式选择非空合法角色集合完成修复。修复请求传入 \`repair_legacy_roles: true\` 与 \`expected_legacy_config\`（GET 返回的旧 config 原样），服务端在同一事务的行锁内核对仍为非法且原配置未改变；旧请求过期或普通 PUT 未标记修复时409，请刷新。修复时原 enabled、适用阶段、证据条件、其他任务条件不得改变（否则409 `LEGACY_GATE_REPAIR_REQUIRED`）；旧非法集合记入修复审计。修复后可依原有效 gate 编辑/处理，不自动重新启动 Run 或重写快照。建议维护前先查看项目门禁配置；合法已办历史不重新审核。系统固化键 REVIEW_REQUIRED/DELIVERY_EVIDENCE 原本由固定服务端常量执行；其历史同名存储行不改变该规则，GET 始终显示真实锁定常量，不修改或创建同名记录。

从旧版直接更新存在授权行为差异：此前仅凭 product 标签进行规划或分析审定的普通 Member 将不再具备该权限，应由项目真实角色授权办理；旧 tester/product gate 需要上述显式修订。部署前识别这些配置并安排有权人员复核，不建议自动批量改角色。
