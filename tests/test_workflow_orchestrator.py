import pytest

from app.workflow.engine.orchestrator import evaluate_workflow_orchestration


def _snapshot(current_node="AGENT", next_node="MANUAL", next_keys=None):
    return [
        {
            "key": "IMPLEMENT",
            "name": "开发",
            "node_config": {
                "node_type": current_node,
                **({"agent_profile_key": "engineering.default"} if current_node == "AGENT" else {}),
            },
            "next_keys": next_keys if next_keys is not None else ["REVIEW"],
        },
        {
            "key": "REVIEW",
            "name": "人工验收",
            "node_config": {"node_type": next_node},
            "next_keys": ["DONE"],
        },
        {
            "key": "DONE",
            "name": "完成",
            "node_config": {"node_type": "SYSTEM"},
            "next_keys": [],
        },
    ]


def test_agent_stage_waits_for_execution_before_planning_next_action():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(), current_stage_key="IMPLEMENT", executions=[]
    )
    assert result["decision"] == "WAITING_FOR_AGENT_EXECUTION"
    assert result["action"] == "PLAN_AGENT_EXECUTION"
    assert result["blockers"] == [{"reason": "NO_ACTIVE_AGENT_EXECUTION"}]


def test_agent_stage_waits_for_human_artifact_review():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
            "artifacts": [{"id": "artifact-1", "review_status": "PENDING"}],
        }],
    )
    assert result["decision"] == "WAITING_FOR_HUMAN_ACCEPTANCE"
    assert result["action"] == "REVIEW_AGENT_ARTIFACTS"



def test_agent_stage_unknown_artifact_review_state_waits_for_human_acceptance():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-unknown", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
            "artifacts": [{"id": "artifact-unknown", "review_status": None}],
        }],
    )
    assert result["decision"] == "WAITING_FOR_HUMAN_ACCEPTANCE"
    assert result["action"] == "REVIEW_AGENT_ARTIFACTS"
    assert "ARTIFACT_REVIEW_STATUS_UNKNOWN" in result["blockers"][0]["reasons"]
    assert result["blockers"][0]["unknown_review_artifact_ids"] == ["artifact-unknown"]


def test_agent_stage_requires_rework_for_rejected_artifacts():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
            "artifacts": [{"id": "artifact-1", "review_status": "REJECTED"}],
        }],
    )
    assert result["decision"] == "REWORK_REQUIRED"
    assert result["action"] == "CREATE_REWORK_EXECUTION"


def test_agent_stage_requires_human_intervention_when_retry_budget_is_exhausted():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-exhausted", "stage_key": "IMPLEMENT", "status": "FAILED",
            "worker_outcome": "FAILED", "attempt_count": 3, "max_retries": 2,
            "artifacts": [],
        }],
    )
    assert result["decision"] == "MANUAL_INTERVENTION_REQUIRED"
    assert result["action"] == "HUMAN_REVIEW_AGENT_FAILURE"
    assert result["blockers"] == [{
        "execution_id": "exec-exhausted",
        "reason": "AGENT_RETRY_BUDGET_EXHAUSTED",
        "attempt_count": 3,
        "max_retries": 2,
    }]


def test_agent_stage_waits_for_scheduled_retry_window():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-retry", "stage_key": "IMPLEMENT", "status": "PLANNED",
            "worker_outcome": None, "attempt_count": 1, "max_retries": 2,
            "available_at": "2026-12-08T14:00:00+08:00", "artifacts": [],
        }],
    )
    assert result["decision"] == "WAITING_FOR_AGENT_RETRY"
    assert result["action"] == "WAIT_FOR_RETRY_WINDOW"
    assert result["blockers"][0]["reason"] == "RETRY_DELAY_NOT_ELAPSED"


def test_fully_accepted_agent_stage_resolves_single_next_human_stage():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
            "artifacts": [{"id": "artifact-1", "review_status": "APPROVED"}],
        }],
    )
    assert result["decision"] == "READY_FOR_NEXT_STAGE"
    assert result["next_stage_key"] == "REVIEW"
    assert result["next_node_type"] == "MANUAL"
    assert result["action"] == "WAIT_FOR_HUMAN_STAGE"


def test_superseded_execution_does_not_block_agent_stage():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[
            {
                "id": "old", "stage_key": "IMPLEMENT", "worker_outcome": "FAILED",
                "superseded_by_execution_id": "new", "artifacts": [],
            },
            {
                "id": "new", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
                "artifacts": [{"id": "artifact-new", "review_status": "APPROVED"}],
            },
        ],
    )
    assert result["decision"] == "READY_FOR_NEXT_STAGE"
    assert result["execution_count"] == 1


def test_multiple_next_stages_require_explicit_branch_evaluation():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(next_keys=["REVIEW", "DONE"]),
        current_stage_key="IMPLEMENT",
        executions=[{
            "id": "exec-1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
            "artifacts": [{"id": "artifact-1", "review_status": "APPROVED"}],
        }],
    )
    assert result["decision"] == "BRANCH_SELECTION_REQUIRED"
    assert result["action"] == "EVALUATE_BRANCH_CONDITIONS"
    assert result["candidate_next_stage_keys"] == ["REVIEW", "DONE"]


def test_manual_stage_never_auto_advances():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(current_node="MANUAL"),
        current_stage_key="IMPLEMENT",
        executions=[],
    )
    assert result["decision"] == "WAITING_FOR_HUMAN"
    assert result["action"] == "HUMAN_STAGE_ACTION"


def test_script_and_subworkflow_nodes_wait_for_real_runtime_adapters():
    for node_type, expected in (
        ("SCRIPT", "WAIT_FOR_APPROVED_SCRIPT_RUNTIME"),
        ("SUBWORKFLOW", "WAIT_FOR_SUBWORKFLOW_RUNTIME"),
    ):
        snapshot = _snapshot(current_node=node_type)
        result = evaluate_workflow_orchestration(
            workflow_snapshot=snapshot, current_stage_key="IMPLEMENT", executions=[]
        )
        assert result["decision"] == "RUNTIME_NOT_CONFIGURED"
        assert result["action"] == expected


def test_missing_current_stage_is_a_configuration_error():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(), current_stage_key="MISSING", executions=[]
    )
    assert result["decision"] == "CONFIGURATION_ERROR"
    assert result["reason"] == "CURRENT_STAGE_NOT_IN_SNAPSHOT"

def test_agent_stage_reports_per_execution_and_artifact_acceptance_ledger():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[
            {
                "id": "exec-approved", "stage_key": "IMPLEMENT",
                "profile_key": "engineering.frontend", "status": "DRY_RUN",
                "worker_outcome": "SUCCEEDED",
                "artifacts": [
                    {"id": "a1", "review_status": "APPROVED"},
                    {"id": "a2", "review_status": "APPROVED"},
                ],
            },
            {
                "id": "exec-pending", "stage_key": "IMPLEMENT",
                "profile_key": "engineering.backend", "status": "PLANNED",
                "worker_outcome": "SUCCEEDED",
                "artifacts": [
                    {"id": "a3", "review_status": "PENDING"},
                    {"id": "a4", "review_status": None},
                ],
            },
        ],
    )
    ledger = result["stage_acceptance"]
    assert ledger["execution_count"] == 2
    assert ledger["accepted_execution_count"] == 1
    assert ledger["all_accepted"] is False
    assert ledger["artifact_counts"] == {
        "total": 4, "approved": 2, "pending": 1, "rejected": 0, "unknown": 1,
    }
    assert [item["execution_id"] for item in ledger["executions"]] == [
        "exec-approved", "exec-pending",
    ]
    assert ledger["executions"][0]["accepted"] is True
    assert ledger["executions"][1]["accepted"] is False
    assert result["decision"] == "WAITING_FOR_HUMAN_ACCEPTANCE"


def test_agent_stage_acceptance_ledger_excludes_superseded_executions():
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(),
        current_stage_key="IMPLEMENT",
        executions=[
            {
                "id": "old", "stage_key": "IMPLEMENT", "worker_outcome": "FAILED",
                "superseded_by_execution_id": "new", "artifacts": [],
            },
            {
                "id": "new", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
                "artifacts": [{"id": "new-artifact", "review_status": "APPROVED"}],
            },
        ],
    )
    ledger = result["stage_acceptance"]
    assert ledger["execution_count"] == 1
    assert ledger["accepted_execution_count"] == 1
    assert ledger["all_accepted"] is True
    assert [item["execution_id"] for item in ledger["executions"]] == ["new"]


def test_declarative_branch_rules_select_approved_path():
    snapshot = _snapshot(next_keys=["REVIEW", "DONE"])
    snapshot[0]["node_config"]["branch_rules"] = [
        {"to": "REVIEW", "when": {"field": "stage_acceptance.all_accepted", "value": True}},
        {"to": "DONE", "default": True},
    ]
    result = evaluate_workflow_orchestration(
        workflow_snapshot=snapshot, current_stage_key="IMPLEMENT",
        executions=[{"id": "e1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
                     "artifacts": [{"id": "a1", "review_status": "APPROVED"}] }],
    )
    assert result["decision"] == "READY_FOR_NEXT_STAGE"
    assert result["next_stage_key"] == "REVIEW"
    assert result["selected_branch_stage_key"] == "REVIEW"


def test_declarative_branch_rules_default_to_rework_for_rejected_artifact():
    snapshot = _snapshot(next_keys=["REVIEW", "REWORK"])
    snapshot.append({"key": "REWORK", "name": "返工", "node_config": {"node_type": "AGENT"}, "next_keys": ["REVIEW"]})
    snapshot[0]["node_config"]["branch_rules"] = [
        {"to": "REVIEW", "when": {"field": "stage_acceptance.all_accepted", "value": True}},
        {"to": "REWORK", "default": True},
    ]
    result = evaluate_workflow_orchestration(
        workflow_snapshot=snapshot, current_stage_key="IMPLEMENT",
        executions=[{"id": "e1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
                     "artifacts": [{"id": "a1", "review_status": "REJECTED"}] }],
    )
    assert result["decision"] == "REWORK_REQUIRED"
    assert result["next_stage_key"] == "REWORK"
    assert result["action"] == "CREATE_REWORK_EXECUTION"


def test_rework_stage_loops_back_to_itself_when_new_artifact_is_rejected():
    snapshot = [
        {"key": "IMPLEMENT", "name": "开发",
         "node_config": {"node_type": "AGENT", "agent_profile_key": "engineering.default"},
         "next_keys": ["REVIEW", "REWORK"]},
        {"key": "REVIEW", "name": "人工验收", "node_config": {"node_type": "MANUAL"},
         "next_keys": ["DONE"]},
        {"key": "REWORK", "name": "返工开发",
         "node_config": {
             "node_type": "AGENT", "agent_profile_key": "engineering.default",
             "branch_rules": [
                 {"to": "REVIEW", "when": {"field": "stage_acceptance.all_accepted", "value": True}},
                 {"to": "REWORK", "default": True},
             ],
         }, "next_keys": ["REVIEW", "REWORK"]},
        {"key": "DONE", "name": "完成", "node_config": {"node_type": "SYSTEM"}, "next_keys": []},
    ]
    result = evaluate_workflow_orchestration(
        workflow_snapshot=snapshot, current_stage_key="REWORK",
        executions=[{
            "id": "rework-attempt-2", "stage_key": "REWORK",
            "worker_outcome": "SUCCEEDED",
            "artifacts": [{"id": "artifact-rework-2", "review_status": "REJECTED"}],
        }],
    )
    assert result["decision"] == "REWORK_REQUIRED"
    assert result["next_stage_key"] == "REWORK"
    assert result["selected_branch_stage_key"] == "REWORK"
    assert result["action"] == "CREATE_REWORK_EXECUTION"


def test_rework_stage_exits_to_human_acceptance_only_after_all_artifacts_approved():
    snapshot = [
        {"key": "IMPLEMENT", "name": "开发",
         "node_config": {"node_type": "AGENT", "agent_profile_key": "engineering.default"},
         "next_keys": ["REVIEW", "REWORK"]},
        {"key": "REVIEW", "name": "人工验收", "node_config": {"node_type": "MANUAL"},
         "next_keys": ["DONE"]},
        {"key": "REWORK", "name": "返工开发",
         "node_config": {
             "node_type": "AGENT", "agent_profile_key": "engineering.default",
             "branch_rules": [
                 {"to": "REVIEW", "when": {"field": "stage_acceptance.all_accepted", "value": True}},
                 {"to": "REWORK", "default": True},
             ],
         }, "next_keys": ["REVIEW", "REWORK"]},
        {"key": "DONE", "name": "完成", "node_config": {"node_type": "SYSTEM"}, "next_keys": []},
    ]
    result = evaluate_workflow_orchestration(
        workflow_snapshot=snapshot, current_stage_key="REWORK",
        executions=[{
            "id": "rework-attempt-2", "stage_key": "REWORK",
            "worker_outcome": "SUCCEEDED",
            "artifacts": [
                {"id": "artifact-rework-2a", "review_status": "APPROVED"},
                {"id": "artifact-rework-2b", "review_status": "APPROVED"},
            ],
        }],
    )
    assert result["decision"] == "READY_FOR_NEXT_STAGE"
    assert result["next_stage_key"] == "REVIEW"
    assert result["selected_branch_stage_key"] == "REVIEW"
    assert result["next_node_type"] == "MANUAL"
    assert result["action"] == "WAIT_FOR_HUMAN_STAGE"


def test_branch_rules_reject_targets_outside_configured_edges():
    snapshot = _snapshot(next_keys=["REVIEW", "DONE"])
    snapshot[0]["node_config"]["branch_rules"] = [
        {"to": "MISSING", "default": True},
    ]
    result = evaluate_workflow_orchestration(
        workflow_snapshot=snapshot, current_stage_key="IMPLEMENT",
        executions=[{"id": "e1", "stage_key": "IMPLEMENT", "worker_outcome": "SUCCEEDED",
                     "artifacts": [{"id": "a1", "review_status": "APPROVED"}] }],
    )
    assert result["decision"] == "BRANCH_SELECTION_REQUIRED"
    assert result["blockers"][0]["reason"] == "BRANCH_TARGET_NOT_CONFIGURED"


def test_orchestrator_scopes_acceptance_to_active_step_instance():
    step = {"id": "step-current", "step_key": "IMPLEMENT", "status": "RUNNING"}
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(), current_stage_key="IMPLEMENT",
        active_step_instance=step,
        executions=[
            {"id": "old", "step_instance_id": "step-old", "stage_key": "IMPLEMENT",
             "worker_outcome": "FAILED", "artifacts":[]},
            {"id": "current", "step_instance_id": "step-current", "stage_key": "IMPLEMENT",
             "worker_outcome": "SUCCEEDED",
             "artifacts":[{"id":"a-current","review_status":"APPROVED"}]},
        ],
    )
    assert result["active_step_instance_id"] == "step-current"
    assert result["stage_acceptance"]["execution_count"] == 1
    assert result["stage_acceptance"]["executions"][0]["execution_id"] == "current"
    assert result["decision"] == "READY_FOR_NEXT_STAGE"
    assert result["mismatched_execution_ids"] == ["old"]


def test_orchestrator_retry_remains_on_same_step_instance():
    step = {"id": "step-current", "step_key": "IMPLEMENT", "status": "RUNNING"}
    result = evaluate_workflow_orchestration(
        workflow_snapshot=_snapshot(), current_stage_key="IMPLEMENT",
        active_step_instance=step,
        executions=[{
            "id":"retry", "step_instance_id":"step-current", "stage_key":"IMPLEMENT",
            "status":"PLANNED", "worker_outcome":None,
            "attempt_count":1, "max_retries":2,
            "available_at":"2099-01-01T00:00:00+00:00", "artifacts":[],
        }],
    )
    assert result["decision"] == "WAITING_FOR_AGENT_RETRY"
    assert result["active_step_instance_id"] == "step-current"
