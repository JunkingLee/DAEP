import pytest
from pydantic import ValidationError

from app.workflow.schemas.nodes import (
    WorkflowNodeConfig,
    validate_workflow_node_config,
)


def test_user_defined_stage_keys_do_not_imply_node_semantics():
    assert validate_workflow_node_config("IMPLEMENT", None)["node_type"] == "MANUAL"
    assert validate_workflow_node_config("DONE", None)["node_type"] == "MANUAL"
    assert validate_workflow_node_config("REVIEW", {"node_type": "AGENT", "agent_profile_key": "review.agent"})["node_type"] == "AGENT"


def test_agent_node_requires_registered_profile_reference():
    with pytest.raises(ValidationError):
        WorkflowNodeConfig(node_type="AGENT")
    config = WorkflowNodeConfig(node_type="AGENT", agent_profile_key="engineering.default")
    assert config.agent_profile_key == "engineering.default"


def test_script_node_accepts_registry_key_but_rejects_inline_code():
    with pytest.raises(ValidationError):
        WorkflowNodeConfig(node_type="SCRIPT", script_registry_key="deploy", command="rm -rf /")
    config = WorkflowNodeConfig(node_type="SCRIPT", script_registry_key="release.publish")
    assert config.script_registry_key == "release.publish"


def test_condition_node_is_declarative_and_rejects_expression_text():
    config = WorkflowNodeConfig(
        node_type="CONDITION",
        condition_rules=[{"field": "task.priority", "operator": "eq", "value": "HIGH"}],
    )
    assert config.condition_rules[0].field == "task.priority"
    with pytest.raises(ValidationError):
        WorkflowNodeConfig(
            node_type="CONDITION",
            condition_rules=[{"field": "__import__('os')", "operator": "eq", "value": "x"}],
        )


def test_subworkflow_depth_is_bounded():
    with pytest.raises(ValidationError):
        WorkflowNodeConfig(node_type="SUBWORKFLOW", subworkflow_template_id="wft_123", subworkflow_max_depth=99)


def test_stage_keys_do_not_create_fixed_sdlc_rules():
    assert validate_workflow_node_config("DONE", {"node_type": "AGENT", "agent_profile_key": "agent.default"})["node_type"] == "AGENT"
    assert validate_workflow_node_config("REVIEW", {"node_type": "SCRIPT", "script_registry_key": "ops.run"})["node_type"] == "SCRIPT"


def test_artifact_declarations_are_typed_and_bounded():
    config = WorkflowNodeConfig(
        node_type="MANUAL",
        inputs=[{"name": "source.commit", "artifact_type": "GIT_COMMIT", "required": True}],
        outputs=[{"name": "review.report", "artifact_type": "REVIEW_REPORT"}],
    )
    assert config.inputs[0].required is True
    with pytest.raises(ValidationError):
        WorkflowNodeConfig(inputs=[{"name": "Bad Name", "artifact_type": "GIT_COMMIT"}])


def test_unknown_configuration_fields_are_rejected():
    with pytest.raises(ValidationError):
        WorkflowNodeConfig(node_type="MANUAL", shell_command="echo unsafe")
