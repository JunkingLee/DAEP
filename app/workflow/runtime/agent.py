"""Guarded Agent-node execution contract for Workflow.

This module deliberately provides registry lookup, authorization planning and a
side-effect-free dry run only. It does not invoke external Agents, dispatch tasks,
read credentials, or publish artifacts.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Mapping

from app.workflow.schemas.nodes import validate_workflow_node_config


_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_ALLOWED_TASK_STATES = frozenset({"READY", "IN_PROGRESS"})


class AgentExecutionDenied(ValueError):
    """Raised when an Agent node cannot be safely planned."""


@dataclass(frozen=True)
class AgentProfile:
    key: str
    enabled: bool = True
    tenant_id: str | None = None
    allowed_project_ids: tuple[str, ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        if not _KEY_RE.fullmatch(self.key):
            raise ValueError("invalid Agent Profile key")
        if self.tenant_id is not None and not self.tenant_id.strip():
            raise ValueError("tenant_id cannot be blank")
        if any(not item.strip() for item in self.allowed_project_ids):
            raise ValueError("allowed project IDs cannot be blank")


class AgentProfileRegistry:
    """Immutable-by-interface registry populated by trusted server bootstrap."""

    def __init__(self, profiles: tuple[AgentProfile, ...] = ()) -> None:
        indexed: dict[str, AgentProfile] = {}
        for profile in profiles:
            if profile.key in indexed:
                raise ValueError(f"duplicate Agent Profile key: {profile.key}")
            indexed[profile.key] = profile
        self._profiles: Mapping[str, AgentProfile] = indexed

    def resolve(self, key: str) -> AgentProfile:
        profile = self._profiles.get(key)
        if profile is None:
            raise AgentExecutionDenied("Agent Profile is not registered")
        if not profile.enabled:
            raise AgentExecutionDenied("Agent Profile is disabled")
        return profile


@dataclass(frozen=True)
class AgentExecutionContext:
    tenant_id: str
    project_id: str
    task_id: str
    workflow_run_id: str
    stage_key: str
    actor_member_id: str
    actor_type: str
    task_status: str
    assignment_status: str

    def __post_init__(self) -> None:
        for name in (
            "tenant_id", "project_id", "task_id", "workflow_run_id",
            "stage_key", "actor_member_id", "actor_type", "task_status",
            "assignment_status",
        ):
            if not str(getattr(self, name) or "").strip():
                raise ValueError(f"{name} is required")


@dataclass(frozen=True)
class AgentExecutionPlan:
    profile_key: str
    tenant_id: str
    project_id: str
    task_id: str
    workflow_run_id: str
    stage_key: str
    initiated_by_member_id: str
    idempotency_key: str
    timeout_seconds: int
    max_retries: int
    retry_delay_seconds: int


def plan_agent_execution(
    node_config: dict,
    context: AgentExecutionContext,
    registry: AgentProfileRegistry,
) -> AgentExecutionPlan:
    """Authorize and normalize a plan; never starts an Agent or mutates state."""
    if context.actor_type != "MEMBER":
        raise AgentExecutionDenied("Workflow Agent execution must be initiated by a Member")
    if context.task_status not in _ALLOWED_TASK_STATES:
        raise AgentExecutionDenied("task is not in an executable state")
    if context.assignment_status != "ACCEPTED":
        raise AgentExecutionDenied("an accepted Agent task assignment is required")

    normalized = validate_workflow_node_config(context.stage_key, node_config)
    if normalized["node_type"] != "AGENT":
        raise AgentExecutionDenied("stage is not an AGENT node")

    profile_key = normalized["agent_profile_key"]
    profile = registry.resolve(profile_key)
    if profile.tenant_id is not None and profile.tenant_id != context.tenant_id:
        raise AgentExecutionDenied("Agent Profile belongs to another tenant")
    if profile.allowed_project_ids and context.project_id not in profile.allowed_project_ids:
        raise AgentExecutionDenied("Agent Profile is not authorized for this project")

    identity = {
        "tenant_id": context.tenant_id,
        "project_id": context.project_id,
        "task_id": context.task_id,
        "workflow_run_id": context.workflow_run_id,
        "stage_key": context.stage_key,
        "profile_key": profile.key,
    }
    digest = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return AgentExecutionPlan(
        profile_key=profile.key,
        tenant_id=context.tenant_id,
        project_id=context.project_id,
        task_id=context.task_id,
        workflow_run_id=context.workflow_run_id,
        stage_key=context.stage_key,
        initiated_by_member_id=context.actor_member_id,
        idempotency_key=f"wfagent_{digest}",
        timeout_seconds=normalized["timeout_seconds"],
        max_retries=normalized["max_retries"],
        retry_delay_seconds=normalized["retry_delay_seconds"],
    )


class DryRunAgentExecutor:
    """Produces a safe preview without calling a profile or touching DAEP state."""

    def execute(self, plan: AgentExecutionPlan) -> dict[str, str | int]:
        return {
            "status": "DRY_RUN",
            "profile_key": plan.profile_key,
            "tenant_id": plan.tenant_id,
            "project_id": plan.project_id,
            "task_id": plan.task_id,
            "workflow_run_id": plan.workflow_run_id,
            "stage_key": plan.stage_key,
            "idempotency_key": plan.idempotency_key,
            "timeout_seconds": plan.timeout_seconds,
            "max_retries": plan.max_retries,
            "retry_delay_seconds": plan.retry_delay_seconds,
            "message": "Plan validated; no Agent was invoked and no state was changed.",
        }
