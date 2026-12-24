from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web2.0" / "src" / "App.vue").read_text(encoding="utf-8")
STORE = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")
WORKBENCH = (ROOT / "web2.0" / "src" / "views" / "WorkbenchView.vue").read_text(encoding="utf-8")
COLLAB = (ROOT / "web2.0" / "src" / "views" / "AgentCollaborationView.vue").read_text(encoding="utf-8")
GOVERNANCE = (ROOT / "web2.0" / "src" / "views" / "GovernanceView.vue").read_text(encoding="utf-8")
SIGN_IN = (ROOT / "web2.0" / "src" / "views" / "SignInView.vue").read_text(encoding="utf-8")
USERS = (ROOT / "web2.0" / "src" / "views" / "UsersAdminView.vue").read_text(encoding="utf-8")
MEMBERS = (ROOT / "web2.0" / "src" / "components" / "ProjectMembersPanel.vue").read_text(encoding="utf-8")


def test_web2_shell_has_required_information_architecture():
    for page in ("portfolio", "overview", "workbench", "agents", "workflow-executions", "collaboration", "governance", "dependencies", "exceptions", "packages"):
        assert f"id: '{page}'" in APP, page
    for component in ("MyAgentsView", "WorkflowExecutionView", "AgentCollaborationView", "GovernanceView", "WorkbenchView"):
        assert f"<{component}" in APP, component


def test_web2_has_role_workbenches_and_governance_controls():
    assert "activePage: 'workbench'" in STORE
    assert "canCreateWorkItems" in WORKBENCH
    # Work-function remains descriptive member metadata, not a workbench routing or permission input.
    assert "currentWorkFunction" not in WORKBENCH
    assert "export const canCreateWorkItems = computed(() => isManager.value);" in STORE
    assert "work_function" in MEMBERS
    assert "独立 QA 验收队列" in WORKBENCH
    # Execution grants are now read in their actual Agent or Task context, not duplicated on Workbench.
    assert "activeExecutionGrants" not in WORKBENCH and "issuedExecutionGrants" not in WORKBENCH
    records = (ROOT / "web2.0" / "src" / "components" / "ExecutionGrantRecords.vue").read_text(encoding="utf-8")
    agent_details = (ROOT / "web2.0" / "src" / "components" / "modals" / "AgentAndGrantModals.vue").read_text(encoding="utf-8")
    task_details = (ROOT / "web2.0" / "src" / "components" / "modals" / "TaskDetailModal.vue").read_text(encoding="utf-8")
    assert '<ExecutionGrantRecords mode="agent"' in agent_details
    assert '<ExecutionGrantRecords v-if="grantRecordsOpen" mode="task"' in task_details
    assert "/api/v1/agent-grants/me" in records and "/api/v1/agent-grants/me/issued" in records
    assert "g.authorized_by_member_id===owner()" in records
    assert 'data-testid="open-handoff-task"' in WORKBENCH
    assert "if (page === 'governance') return isReviewer.value" in STORE
    assert "canAccessPage('governance')" in APP
    assert "loadGovernanceData" in GOVERNANCE
    assert "门禁配置 (Gates)" in GOVERNANCE
    assert "决策台账" in GOVERNANCE


def test_web2_has_agent_collaboration_surface():
    for marker in ("Agent 项目绑定审核", "能力匹配", "跨成员委派", "bindingRequests", "loadCollaborationData"):
        assert marker in COLLAB


def test_web2_uses_responsive_component_layouts():
    styles = (ROOT / "web2.0" / "src" / "studio.css").read_text(encoding="utf-8")
    assert "primary-nav" in APP and "agenda-grid" in WORKBENCH
    assert "@media(max-width:860px)" in styles
    assert ".primary-nav {position:fixed" in styles and "env(safe-area-inset-bottom)" in styles
    for source in (GOVERNANCE, COLLAB):
        assert "flex" in source
        assert "lg:" in source or "md:" in source or "sm:" in source


def test_old_frontend_tree_is_not_part_of_the_product():
    assert not (ROOT / "web").exists()
    assert (ROOT / "web2.0" / "index.html").is_file()
    assert "daep-sidebar" not in APP
    assert "ROLE-AWARE WORKSPACE" not in APP


def test_web2_authentication_uses_account_password():
    assert "login-username" in SIGN_IN
    assert "login-password" in SIGN_IN
    assert "await login(username.value, password.value)" in SIGN_IN
    assert "API / MCP 使用独立 Token" in SIGN_IN


def test_web2_platform_admin_has_user_management_surface():
    assert "用户" in USERS
    assert "平台成员列表" in USERS
    assert "loadUsers" in STORE
    assert "api<PlatformMember[]>" in STORE or "api<PlatformMember" in STORE


def test_web2_project_member_management_uses_member_directory_api():
    assert "/member-candidates" in MEMBERS
    assert "work_function" in MEMBERS
    assert "canGrantManager" in MEMBERS and "canGrantOwner" in MEMBERS


def test_web2_page_access_is_role_scoped():
    assert "canAccessPage" in STORE
    assert "if (!canAccessPage(page))" in STORE
    assert "navigateTo" in STORE
