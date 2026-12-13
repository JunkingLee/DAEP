from app.core.access.policies import task_project
from app.core.database.connection import begin_serialized_write
from app.core.database.context import _agent_ctx
from app.core.service_types import GrantServices, WorkflowServices
from app.workflow.engine.governance import (
    active_workflow_run_stages,
    enforce_project_gate,
    enforce_workflow_exit,
    enforce_workflow_stage,
    enforce_workflow_transition,
    project_gate_config,
    project_workflow_config,
)
from app.workflow.engine.transitions import build_workflow_transition_services
from app.workflow.engine.work_packages import build_work_package_services


def build_workflow_services(*, grants: GrantServices, event, now) -> WorkflowServices:
    packages = build_work_package_services(now=now, event=event)
    transitions = build_workflow_transition_services(
        begin_serialized_write=begin_serialized_write,
        _lock_agent_policy_task=grants["_lock_agent_policy_task"],
        task_project=task_project,
        active_workflow_run_stages=active_workflow_run_stages,
        project_workflow_config=project_workflow_config,
        enforce_workflow_exit=enforce_workflow_exit,
        enforce_workflow_transition=enforce_workflow_transition,
        enforce_workflow_stage=enforce_workflow_stage,
        enforce_project_gate=enforce_project_gate,
        project_gate_config=project_gate_config,
        _close_task_agent_grants=grants["_close_task_agent_grants"],
        event=event,
        now=now,
        _agent_ctx=_agent_ctx,
    )

    return {**transitions, "sync_work_package_parent": packages["sync_work_package_parent"]}
