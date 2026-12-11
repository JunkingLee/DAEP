from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web2.0" / "src" / "App.vue").read_text(encoding="utf-8")
STORE = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")
AGENTS = (ROOT / "web2.0" / "src" / "views" / "MyAgentsView.vue").read_text(encoding="utf-8")
COLLAB = (ROOT / "web2.0" / "src" / "views" / "AgentCollaborationView.vue").read_text(encoding="utf-8")
MODALS = (ROOT / "web2.0" / "src" / "components" / "modals" / "AgentAndGrantModals.vue").read_text(encoding="utf-8")


def test_agent_management_is_registered_in_the_web2_navigation():
    assert "id: 'agents'" in APP
    assert "<MyAgentsView" in APP
    assert "我的 Agent" in APP


def test_agent_management_loads_owned_agents_and_renders_empty_state():
    assert "loadMyAgents" in AGENTS
    assert "还没有创建 Agent" in AGENTS
    assert "创建第一个 Agent" in AGENTS
    assert "rotateToken" in AGENTS
    assert "bindAgentProjectId" in AGENTS


def test_agent_creation_shows_one_time_token_and_mcp_configuration():
    assert "api<{ id: string; name: string; token: string }>('/api/v1/agents'" in MODALS
    assert "一次性 MCP 凭证" in MODALS
    assert "appState.modals.agentTokenPayload" in MODALS
    assert "复制 Token" in MODALS


def test_agent_management_actions_are_wired_to_api_endpoints():
    for marker in (
        "/tokens/revoke",
        "/api/v1/agents/",
        "revokeAllAgentTokens",
        "unbindAgentProject",
        "bindAgentProjectId",
    ):
        assert marker in MODALS or marker in AGENTS, marker


def test_agent_project_binding_uses_owner_request_and_manager_review_flow():
    assert "bindAgentProjectId" in AGENTS
    assert "Agent 项目绑定审核" in COLLAB
    assert "bindingRequests" in COLLAB
    assert "isManager" in COLLAB
    assert "approve" in COLLAB and "reject" in COLLAB


def test_agent_detail_exposes_grant_and_credential_management():
    for marker in ("签发 Agent 任务执行授权", "submitExecutionGrant", "/agent-grants", "Collaboration Grants"):
        assert marker in MODALS


def test_member_collaboration_grants_are_owner_scoped_and_revocable():
    assert "协作授权收件箱" in AGENTS
    assert "myCollaborationGrants" in AGENTS
    assert "revokeCollabGrant" in MODALS
    assert "/api/v1/members/me/collaboration-grants" in STORE


def test_collaboration_grant_audit_and_renewal_surfaces_are_present():
    assert "协作授权管理 (Collaboration Grants)" in MODALS
    assert "协作授权审计历史" in MODALS
    assert "renewCollabGrant" in MODALS or "/renew" in MODALS
    assert "collaboration-grant-audit" in MODALS
