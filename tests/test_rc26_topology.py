from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web2.0" / "src" / "App.vue").read_text(encoding="utf-8")
AGENTS = (ROOT / "web2.0" / "src" / "views" / "AgentCollaborationView.vue").read_text(encoding="utf-8")
WORKBENCH = (ROOT / "web2.0" / "src" / "views" / "WorkbenchView.vue").read_text(encoding="utf-8")
PACKAGES = (ROOT / "web2.0" / "src" / "views" / "WorkPackagesView.vue").read_text(encoding="utf-8")
REQUIREMENTS = (ROOT / "web2.0" / "src" / "views" / "RequirementAnalysisView.vue").read_text(encoding="utf-8")
DETAIL = (ROOT / "web2.0" / "src" / "components" / "modals" / "TaskDetailModal.vue").read_text(encoding="utf-8")
STORE = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")


def test_agent_topology_uses_project_scoped_registry_and_work_health():
    assert "AgentCollaborationView" in APP
    assert "loadCollaborationData" in AGENTS and "projectAgents" in AGENTS
    assert "在线 · 空闲" in AGENTS and "执行中" in AGENTS and "离线" in AGENTS
    assert "workHealthItems" in STORE


def test_topology_maps_agent_identity_to_work_packages():
    assert "agent_name" in AGENTS and "member_id" in AGENTS
    assert "availableDelegationAgents" in AGENTS


def test_project_delegation_board_uses_project_scoped_history():
    assert "跨成员委派" in AGENTS
    assert "appState.delegations" in AGENTS
    assert "/api/v1/projects/" in AGENTS and "/delegations" in AGENTS
    assert "ACCEPTED" in AGENTS and "REJECTED" in AGENTS


def test_agent_matching_panel_is_explainable_and_manual():
    assert "agent-matches?" in AGENTS
    assert "matchLoaded" in AGENTS
    assert "runCapabilityMatch" in AGENTS


def test_task_detail_surfaces_delegation_dependency_and_delivery_trace():
    assert "TaskDetailModal" in APP
    assert "dependencies" in DETAIL
    assert "work-timeline" in DETAIL or "timeline" in DETAIL
    assert "artifact" in DETAIL.lower()


def test_task_detail_has_manual_work_package_creation_review_and_candidate_selection():
    assert "WorkPackagesView" in APP
    assert "work-packages" in PACKAGES
    assert "/review" in PACKAGES
    assert "/reassign" in PACKAGES


def test_coordination_workbench_exposes_exception_triage_and_reassignment():
    assert "coordinationData" in STORE
    assert "unclaimed_tasks" in STORE
    assert "pending_delegations" in STORE
    assert "scan-health" in PACKAGES
    assert "reassign" in PACKAGES


def test_requirement_creation_and_acceptance_criteria_are_supported():
    assert "acceptance_criteria" in REQUIREMENTS
    assert "验收标准" in REQUIREMENTS
    assert "/requirement-analyses" in REQUIREMENTS


def test_task_detail_renders_readable_collaboration_timeline():
    assert "timeline" in DETAIL.lower()
    assert "work-timeline" in DETAIL or "events" in DETAIL


def test_task_actions_follow_project_roles_and_human_review_boundary():
    assert "isReviewer" in PACKAGES or "isManager" in PACKAGES
    assert "review" in PACKAGES
    assert "canAccessPage" in STORE


def test_work_package_creation_requires_explicit_registered_agent_selection():
    assert "agent_name" in PACKAGES
    assert "assignee_member_id" in PACKAGES or "assignee" in PACKAGES


def test_task_timeline_distinguishes_agent_actor_identity():
    assert "actor_type" in DETAIL or "actor_name" in DETAIL or "agent_id" in DETAIL


def test_workbench_exposes_role_scoped_creation_and_actual_review_queue():
    assert "currentWorkFunction" not in WORKBENCH
    assert "export const canCreateWorkItems = computed(() => isManager.value);" in STORE
    assert "canCreateWorkItems && !isProjectClosed" in WORKBENCH
    assert "appState.modals.createRequirement" in WORKBENCH
    assert "appState.modals.createTask" in WORKBENCH
    assert "原始需求录入与评审" in WORKBENCH
    assert "appState.activeRequirementId=selectedQa.requirement_id" in WORKBENCH
    assert "isReviewer && selectedQa.state==='PENDING'" in WORKBENCH
    assert "独立 QA 验收队列" in WORKBENCH
    assert "需求交付与验收队列" not in WORKBENCH
    assert "productQueue" not in WORKBENCH
    assert "const canReview=computed(()=>isReviewer.value&&!isProjectClosed.value);" in REQUIREMENTS
