from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLLAB = (ROOT / "web2.0" / "src" / "views" / "AgentCollaborationView.vue").read_text(encoding="utf-8")
PACKAGES = (ROOT / "web2.0" / "src" / "views" / "WorkPackagesView.vue").read_text(encoding="utf-8")
EXCEPTIONS = (ROOT / "web2.0" / "src" / "views" / "ExceptionsInboxView.vue").read_text(encoding="utf-8")
TASK = (ROOT / "web2.0" / "src" / "components" / "modals" / "TaskDetailModal.vue").read_text(encoding="utf-8")
WORK = (ROOT / "web2.0" / "src" / "components" / "modals" / "ProjectAndWorkModals.vue").read_text(encoding="utf-8")
WORKBENCH = (ROOT / "web2.0" / "src" / "views" / "WorkbenchView.vue").read_text(encoding="utf-8")
STORE = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")


def test_web2_agent_topology_uses_project_scoped_registry_and_presence():
    assert "appState.projectAgents" in COLLAB
    assert "loadCollaborationData" in COLLAB
    assert "AVAILABLE" in COLLAB and "BUSY" in COLLAB
    assert "filteredProjectAgents" in COLLAB
    assert "DAEP 不托管或唤醒 Agent Runtime" in COLLAB


def test_web2_topology_maps_agent_identity_to_work_packages():
    assert "agent_name" in COLLAB and "member_id" in COLLAB
    assert "agent_name" in PACKAGES and "assignee_member_id" in PACKAGES


def test_web2_project_delegation_board_uses_project_scoped_history():
    assert "appState.delegations" in COLLAB
    assert "跨成员委派" in COLLAB
    for status in ("PENDING", "ACCEPTED", "REJECTED"):
        assert status in COLLAB


def test_web2_agent_matching_is_explainable_and_manual():
    assert "agent-matches" in COLLAB
    assert "能力匹配" in COLLAB
    assert "required_capabilities" in COLLAB or "capabilities" in COLLAB
    assert "recommend" in COLLAB.lower()


def test_web2_task_detail_surfaces_delegation_dependency_and_delivery_trace():
    assert "跨成员委派" in COLLAB
    assert "依赖" in TASK
    assert "/work-packages" in TASK
    assert "/work-timeline" in TASK


def test_web2_task_detail_supports_manual_work_package_creation_and_review():
    assert "createWorkPackage" in TASK
    assert "reviewWorkPackage" in TASK
    assert "work-packages" in TASK
    assert "assignee_member_id" in WORK
    assert "agent_name" in WORK


def test_web2_coordination_workbench_exposes_exception_triage_and_reassignment():
    for marker in ("未认领任务", "待审核任务", "待响应委派", "scan-stalled", "/work-packages/"):
        assert marker in EXCEPTIONS


def test_web2_requirement_creation_captures_acceptance_criteria():
    assert "验收标准" in WORK
    assert "acceptance_criteria" in WORK


def test_web2_task_detail_renders_collaboration_timeline():
    assert "work-timeline" in TASK
    assert "actor_name" in TASK
    assert "actor_type" in TASK


def test_web2_task_actions_follow_project_roles_and_human_review_boundary():
    assert "isReviewer" in TASK and "isManager" in TASK
    assert "Agent cannot review" in (ROOT / "app" / "main.py").read_text(encoding="utf-8") or "Agent cannot approve" in (ROOT / "app" / "main.py").read_text(encoding="utf-8")


def test_web2_work_package_creation_requires_explicit_agent_identity():
    assert "createWorkPackage" in TASK
    assert "assignee_member_id" in WORK
    assert "agent_name" in WORK


def test_web2_task_timeline_distinguishes_agent_actor_identity():
    assert "actor_type" in TASK
    assert "agent_id" in TASK or "agent_name" in TASK


def test_web2_product_workbench_exposes_requirement_and_task_workflows():
    assert "'product'" in WORKBENCH or "product" in WORKBENCH
    assert "createRequirement" in WORK
    assert "createTask" in WORK
    assert "currentWorkFunction" in WORKBENCH or "effectiveRole" in WORKBENCH
