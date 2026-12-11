from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web2.0" / "src" / "App.vue").read_text(encoding="utf-8")
WORKBENCH = (ROOT / "web2.0" / "src" / "views" / "WorkbenchView.vue").read_text(encoding="utf-8")
GOVERNANCE = (ROOT / "web2.0" / "src" / "views" / "GovernanceView.vue").read_text(encoding="utf-8")


def test_role_workbench_is_mounted_in_the_web2_shell():
    assert "id: 'workbench'" in APP
    assert "<WorkbenchView" in APP
    assert "selectedRoleView" in WORKBENCH
    assert "effectiveRole" in WORKBENCH


def test_workbench_switches_between_project_roles():
    for role in ("manager", "product", "developer", "tester", "reviewer"):
        assert f"'{role}'" in WORKBENCH
    assert "roleLensLabel" in WORKBENCH
    assert "currentProjectRole" in WORKBENCH


def test_workbench_shows_personal_agent_and_collaboration_context():
    assert "我的本地 Agent" in WORKBENCH
    assert "myCollaborationGrants" in WORKBENCH
    assert "navigateTo" in WORKBENCH


def test_workbench_separates_agent_owner_and_grant_issuer_views():
    assert "我的 Agent 获得的授权" in WORKBENCH
    assert "我签发的授权" in WORKBENCH
    assert "myIssuedTaskGrants" in WORKBENCH
    assert "g.scope.join" in WORKBENCH
    assert "allowed_actions" not in WORKBENCH


def test_workflow_and_gate_designer_are_embedded_in_governance():
    assert "WorkflowCanvasEditor" in GOVERNANCE
    assert "workflowSectionTab" in GOVERNANCE
    assert "customAndLockedGates" in GOVERNANCE
    assert "流程模板库" in GOVERNANCE
    assert "门禁配置 (Gates)" in GOVERNANCE


def test_governance_reads_current_project_workflow_and_policy():
    assert "loadGovernanceData" in GOVERNANCE
    assert "appState.workflow" in GOVERNANCE
    assert "appState.workflowTemplates" in GOVERNANCE
    assert "quality" in GOVERNANCE.lower()
