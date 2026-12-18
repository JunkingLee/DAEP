from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOVERNANCE = (ROOT / "web2.0" / "src" / "views" / "GovernanceView.vue").read_text(encoding="utf-8")
CANVAS = (ROOT / "web2.0" / "src" / "components" / "WorkflowCanvasEditor.vue").read_text(encoding="utf-8")
EXECUTION = (ROOT / "web2.0" / "src" / "views" / "WorkflowExecutionView.vue").read_text(encoding="utf-8")
TASK_DETAIL = (ROOT / "web2.0" / "src" / "components" / "modals" / "TaskDetailModal.vue").read_text(encoding="utf-8")
MAIN = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
MAIN_APP = "\n".join((MAIN, (ROOT / "app" / "workflow" / "api" / "configuration.py").read_text(encoding="utf-8"), (ROOT / "app" / "api" / "projects" / "members.py").read_text(encoding="utf-8"), (ROOT / "app" / "workflow" / "engine" / "governance.py").read_text(encoding="utf-8"), (ROOT / "app" / "workflow" / "engine" / "transitions.py").read_text(encoding="utf-8"), (ROOT / "app" / "core" / "quality" / "services.py").read_text(encoding="utf-8")))


def test_workflow_designer_supports_stage_canvas_and_node_lifecycle():
    assert "WorkflowCanvasEditor" in GOVERNANCE
    assert "stages" in CANVAS
    for marker in ("connect-next", "connect-reject", "disconnect-next", "drop-new-node", "sync-order"):
        assert marker in CANVAS


def test_workflow_runtime_only_offers_configured_next_stages():
    assert "current_stage_key" in EXECUTION
    assert "next_keys" in MAIN_APP
    assert "current_stage_key" in MAIN_APP
    assert "enforce_workflow_transition" in MAIN_APP


def test_project_gate_designer_exposes_policy_fields_and_locked_system_gates():
    for marker in ("required_roles", "required_evidence", "required_all_tasks_done", "applies_to"):
        assert marker in MAIN_APP
    assert "系统强制" in GOVERNANCE or "REVIEW_REQUIRED" in GOVERNANCE
    assert "System governance gate cannot be disabled or weakened" in MAIN_APP
    assert "REVIEW_REQUIRED" in MAIN_APP and "DELIVERY_EVIDENCE" in MAIN_APP


def test_workflow_backend_keeps_project_scope_and_system_governance():
    for marker in (
        "@app.get('/api/v1/projects/{pid}/workflow')",
        "@app.put('/api/v1/projects/{pid}/workflow')",
        "@app.get('/api/v1/projects/{pid}/gates')",
        "@app.put('/api/v1/projects/{pid}/gates/{gate_key}')",
        "Project manager or platform administrator required",
        "System governance requires a REVIEW stage",
        "task.workflow.transitioned",
        "project.workflow.updated",
    ):
        assert marker in MAIN_APP, marker


def test_workflow_designer_supports_builtin_and_custom_template_catalog():
    for marker in ("流程模板库", "一键应用模板", "workflowTemplates", "workflowSectionTab", "templateCategory"):
        assert marker in GOVERNANCE
    for marker in ("WorkflowTemplateCreateIn", "workflow-templates", "validate_workflow_template_stages"):
        assert marker in MAIN_APP


def test_workflow_designer_supports_typed_node_configuration():
    for marker in ("AGENT", "SCRIPT", "CONDITION", "SUBWORKFLOW", "SYSTEM"):
        assert marker in CANVAS or marker in EXECUTION
    assert "node_config" in MAIN_APP
    assert "validate_workflow_node_config" in MAIN_APP


def test_workflow_execution_view_distinguishes_node_types_and_retry_lineage():
    for marker in ("AGENT:'Agent 节点'", "SCRIPT:'脚本节点'", "CONDITION:'条件判断节点'", "SUBWORKFLOW:'子流程节点'", "SYSTEM:'系统节点'"):
        assert marker in EXECUTION
    assert "retry_of_execution_id" in EXECUTION
    assert "驳回" in EXECUTION and "返工" in EXECUTION


def test_workflow_stage_approval_target_is_project_scoped_human():
    for marker in (
        "approval_member_id",
        "Workflow approver must be a current human member of the project",
        "Workflow approval role must have at least one current human member in the project",
        "Workflow templates cannot bind an approval person",
        "requires the configured approver",
    ):
        assert marker in MAIN_APP
    assert "指定项目成员" in GOVERNANCE
    assert "appState.projectMembers" in GOVERNANCE


def test_workflow_approval_membership_is_preserved_on_project_member_removal():
    project_routes = ROOT / "app" / "api" / "projects"
    safeguard = (project_routes / "member_role_changes.py").read_text(encoding="utf-8")
    membership = (project_routes / "members.py").read_text(encoding="utf-8")
    approvals = (project_routes / "governance.py").read_text(encoding="utf-8")
    assert "Cannot remove a project member who is directly configured as a Workflow approver" in safeguard
    assert "the last project member for a Workflow approval role" in safeguard
    assert "protect_workflow_approver(c, pid, member_id, target['role'], removing=True)" in membership
    assert "protect_workflow_approver(c, pid, member_id, previous_role)" in approvals
    assert "protect_workflow_approver(c, pid, payload['member_id'], current)" in approvals

def test_workflow_transition_services_are_extracted_from_application_composition():
    transitions = (ROOT / "app" / "workflow" / "engine" / "transitions.py").read_text(encoding="utf-8")
    for marker in ("build_workflow_transition_services", "def transition_task_workflow", "def enforce_task_review_request", "def enforce_orchestrated_stage_exit", "task.workflow.transitioned"):
        assert marker in transitions
    for marker in ("def transition_task_workflow", "def enforce_task_review_request", "def enforce_orchestrated_stage_exit"):
        assert marker not in MAIN

def test_task_quality_services_are_extracted_from_application_composition():
    services = (ROOT / "app" / "core" / "quality" / "services.py").read_text(encoding="utf-8")
    for marker in ("build_task_quality_services", "def evaluate_task_quality_for_stage", "def regression_quality_gate", "def ensure_task_regressions", "def record_project_quality_risks"):
        assert marker in services
    for marker in ("def evaluate_task_quality_for_stage", "def regression_quality_gate", "def ensure_task_regressions", "def record_project_quality_risks"):
        assert marker not in MAIN
