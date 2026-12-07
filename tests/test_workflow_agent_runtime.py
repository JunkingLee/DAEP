import pytest

from app.workflow_agent_runtime import (
    AgentExecutionContext,
    AgentExecutionDenied,
    AgentProfile,
    AgentProfileRegistry,
    DryRunAgentExecutor,
    plan_agent_execution,
)


def context(**overrides):
    values = {
        "tenant_id": "tenant-a",
        "project_id": "project-a",
        "task_id": "task-a",
        "workflow_run_id": "run-a",
        "stage_key": "IMPLEMENT",
        "actor_member_id": "member-a",
        "actor_type": "MEMBER",
        "task_status": "IN_PROGRESS",
        "assignment_status": "ACCEPTED",
    }
    values.update(overrides)
    return AgentExecutionContext(**values)


def registry(profile=None):
    return AgentProfileRegistry((profile or AgentProfile(
        key="engineering.default",
        tenant_id="tenant-a",
        allowed_project_ids=("project-a",),
    ),))


def config(**overrides):
    values = {
        "node_type": "AGENT",
        "agent_profile_key": "engineering.default",
        "timeout_seconds": 120,
        "max_retries": 2,
        "retry_delay_seconds": 15,
    }
    values.update(overrides)
    return values


def test_agent_execution_plan_is_scoped_and_deterministic():
    first = plan_agent_execution(config(), context(), registry())
    second = plan_agent_execution(config(), context(), registry())
    assert first.idempotency_key == second.idempotency_key
    assert first.idempotency_key.startswith("wfagent_")
    assert first.timeout_seconds == 120
    assert first.max_retries == 2


@pytest.mark.parametrize("changes", [
    {"tenant_id": "tenant-b"},
    {"project_id": "project-b"},
])
def test_agent_profile_scope_is_enforced(changes):
    with pytest.raises(AgentExecutionDenied):
        plan_agent_execution(config(), context(**changes), registry())


def test_disabled_or_unknown_profile_is_rejected():
    with pytest.raises(AgentExecutionDenied, match="disabled"):
        plan_agent_execution(
            config(),
            context(),
            registry(AgentProfile(key="engineering.default", enabled=False)),
        )
    with pytest.raises(AgentExecutionDenied, match="not registered"):
        plan_agent_execution(config(agent_profile_key="unknown.profile"), context(), registry())


@pytest.mark.parametrize("changes", [
    {"actor_type": "AGENT"},
    {"task_status": "DONE"},
    {"assignment_status": "ASSIGNED"},
])
def test_execution_requires_member_actor_open_task_and_accepted_assignment(changes):
    with pytest.raises(AgentExecutionDenied):
        plan_agent_execution(config(), context(**changes), registry())


def test_dry_run_does_not_invoke_agent_and_returns_only_plan_metadata():
    plan = plan_agent_execution(config(), context(), registry())
    result = DryRunAgentExecutor().execute(plan)
    assert result["status"] == "DRY_RUN"
    assert result["task_id"] == "task-a"
    assert "token" not in result
    assert "prompt" not in result
    assert "message" in result


def test_registry_rejects_duplicate_or_invalid_keys():
    with pytest.raises(ValueError, match="duplicate"):
        AgentProfileRegistry((
            AgentProfile(key="same.profile"),
            AgentProfile(key="same.profile"),
        ))
    with pytest.raises(ValueError, match="invalid"):
        AgentProfile(key="Bad Key")
