"""Safe, declarative schema primitives for Workflow node configuration.

This module intentionally describes execution capabilities without executing them.
Agent dispatch, script execution and subworkflow orchestration remain separate runtime
integrations and must not be inferred from a node's declared type.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


NODE_TYPES = ("MANUAL", "AGENT", "SCRIPT", "CONDITION", "SUBWORKFLOW", "SYSTEM")
ARTIFACT_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
FIELD_PATH_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.]{0,127}$")
REGISTRY_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ArtifactDeclaration(StrictModel):
    name: str = Field(min_length=1, max_length=64)
    artifact_type: str = Field(min_length=1, max_length=80)
    required: bool = False
    description: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not ARTIFACT_NAME_RE.fullmatch(value):
            raise ValueError("artifact name must be a lowercase identifier")
        return value

    @field_validator("artifact_type")
    @classmethod
    def validate_artifact_type(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Z][A-Z0-9_.-]{0,79}", value):
            raise ValueError("artifact_type must be an uppercase identifier")
        return value


class ConditionRule(StrictModel):
    field: str = Field(min_length=1, max_length=128)
    operator: Literal["eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "exists"]
    value: Any = None

    @field_validator("field")
    @classmethod
    def validate_field(cls, value: str) -> str:
        if not FIELD_PATH_RE.fullmatch(value):
            raise ValueError("condition field must be a safe dotted identifier")
        return value

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: Any) -> Any:
        if isinstance(value, (dict, tuple, set)):
            raise ValueError("condition values must be JSON scalars or scalar arrays")
        if isinstance(value, list):
            if len(value) > 50 or any(isinstance(x, (dict, list, tuple, set)) for x in value):
                raise ValueError("condition arrays must contain at most 50 scalar values")
        elif value is not None and not isinstance(value, (str, int, float, bool)):
            raise ValueError("condition value must be a JSON scalar")
        if isinstance(value, str) and len(value) > 500:
            raise ValueError("condition string value is too long")
        return value


class WorkflowGateConfig(StrictModel):
    enabled: bool = False
    key: str | None = Field(default=None, min_length=1, max_length=80)
    approver_member_ids: list[str] = Field(default_factory=list, max_length=20)
    approved_next_key: str | None = Field(default=None, min_length=1, max_length=80)
    rejected_next_key: str | None = Field(default=None, min_length=1, max_length=80)


class WorkflowNodeConfig(StrictModel):
    config_version: Literal[1] = 1
    node_type: Literal["MANUAL", "AGENT", "SCRIPT", "CONDITION", "SUBWORKFLOW", "SYSTEM"] = "MANUAL"
    inputs: list[ArtifactDeclaration] = Field(default_factory=list, max_length=50)
    outputs: list[ArtifactDeclaration] = Field(default_factory=list, max_length=50)

    # References point to server-managed registries; arbitrary code, shell commands,
    # credentials, URLs and inline prompts are deliberately not accepted here.
    agent_profile_key: str | None = Field(default=None, min_length=1, max_length=64)
    script_registry_key: str | None = Field(default=None, min_length=1, max_length=64)
    condition_rules: list[ConditionRule] = Field(default_factory=list, max_length=20)
    condition_match: Literal["ALL", "ANY"] = "ALL"
    subworkflow_template_id: str | None = Field(default=None, min_length=1, max_length=120)
    subworkflow_max_depth: int = Field(default=3, ge=1, le=5)
    timeout_seconds: int = Field(default=3600, ge=30, le=86400)
    max_retries: int = Field(default=0, ge=0, le=5)
    retry_delay_seconds: int = Field(default=30, ge=1, le=3600)
    gate: WorkflowGateConfig | None = None
    actor_member_ids: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("agent_profile_key", "script_registry_key")
    @classmethod
    def validate_registry_key(cls, value: str | None) -> str | None:
        if value is not None and not REGISTRY_KEY_RE.fullmatch(value):
            raise ValueError("registry key must be a lowercase identifier")
        return value

    @model_validator(mode="after")
    def validate_type_specific_fields(self):
        if self.node_type != "AGENT" and self.agent_profile_key is not None:
            raise ValueError("agent_profile_key is only valid for AGENT nodes")
        if self.node_type != "SCRIPT" and self.script_registry_key is not None:
            raise ValueError("script_registry_key is only valid for SCRIPT nodes")
        if self.node_type != "CONDITION" and self.condition_rules:
            raise ValueError("condition_rules are only valid for CONDITION nodes")
        if self.node_type != "SUBWORKFLOW" and self.subworkflow_template_id is not None:
            raise ValueError("subworkflow_template_id is only valid for SUBWORKFLOW nodes")
        if self.node_type == "AGENT" and not self.agent_profile_key:
            raise ValueError("AGENT nodes require a registered agent_profile_key")
        if self.node_type == "SCRIPT" and not self.script_registry_key:
            raise ValueError("SCRIPT nodes require an approved script_registry_key")
        if self.node_type == "CONDITION" and not self.condition_rules:
            raise ValueError("CONDITION nodes require at least one declarative rule")
        if self.node_type == "SUBWORKFLOW" and not self.subworkflow_template_id:
            raise ValueError("SUBWORKFLOW nodes require a template reference")
        if self.gate is not None and self.gate.enabled:
            if not self.gate.key:
                raise ValueError("enabled gates require an explicit gate key")
            if not self.gate.approver_member_ids:
                raise ValueError("enabled gates require at least one configured approver member")
            if not self.gate.rejected_next_key:
                raise ValueError("enabled gates require a configured rejected_next_key")
        if self.node_type in ("MANUAL", "SYSTEM") and self.max_retries:
            raise ValueError("MANUAL and SYSTEM nodes cannot configure automatic retries")
        return self


def validate_workflow_node_config(stage_key: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a node config; legacy stages default to MANUAL."""
    key = str(stage_key or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,39}", key):
        raise ValueError("invalid workflow stage key")
    data = dict(payload or {})
    if "node_type" not in data:
        data["node_type"] = "MANUAL"
    # Stage keys are user-defined identifiers. Runtime semantics must come from
    # the Workflow Definition, not from historical names such as DONE/REVIEW.
    return WorkflowNodeConfig.model_validate(data).model_dump(mode="json")


def validate_node_config_or_raise(stage_key: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    """Translate Pydantic errors to a compact ValueError for API adapters."""
    try:
        return validate_workflow_node_config(stage_key, payload)
    except ValidationError as exc:
        raise ValueError(exc.errors(include_url=False)) from exc
