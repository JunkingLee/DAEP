from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web2.0" / "src" / "App.vue").read_text(encoding="utf-8")
WORKBENCH = (ROOT / "web2.0" / "src" / "views" / "WorkbenchView.vue").read_text(encoding="utf-8")
GOVERNANCE = (ROOT / "web2.0" / "src" / "views" / "GovernanceView.vue").read_text(encoding="utf-8")


def test_role_workbench_is_mounted_in_the_web2_shell():
    assert "id: 'workbench'" in APP
    assert "<WorkbenchView" in APP
    assert "/api/v1/me/workbench" in WORKBENCH
    assert "selectedRoleView" not in WORKBENCH


def test_workbench_opens_tasks_and_results_in_place():
    assert "appState.activeTaskId = item.id" in WORKBENCH
    assert "appState.taskFocus = 'results'" in WORKBENCH
    assert "canCreateWorkItems" in WORKBENCH


def test_workbench_shows_personal_agent_and_collaboration_context():
    assert "我的本地 Agent" in WORKBENCH
    assert "myCollaborationGrants" in WORKBENCH
    assert "navigateTo" in WORKBENCH


def test_workbench_separates_agent_owner_and_grant_issuer_views():
    assert 'class="grants"' not in WORKBENCH
    assert "myIssuedTaskGrants" not in WORKBENCH
    records = (ROOT / "web2.0/src/components/ExecutionGrantRecords.vue").read_text(encoding="utf-8")
    assert "/api/v1/agent-grants/me" in records
    assert "/api/v1/agent-grants/me/issued" in records
    assert "g.scope.join" in records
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
