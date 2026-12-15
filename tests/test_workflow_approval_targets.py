"""Contract tests for the project Workflow approval target and editor payload."""
from unittest import TestCase
from fastapi import HTTPException
from pydantic import ValidationError

from app.main import (
    WorkflowStageIn,
    enforce_workflow_exit,
    validate_workflow_approval_targets,
    validate_workflow_template_stages,
)


def stage(**updates):
    return WorkflowStageIn.model_validate({
        'name': 'Review', 'key': 'REVIEW', 'order': 1, 'next_keys': ['DONE'], **updates,
    }).model_dump()


def test_unset_approval_member_preserves_role():
    for value in (None, '', '  '):
        review = stage(approval_member_id=value, approval_role='reviewer')
        validate_workflow_approval_targets([review], [{'member_id': 'r', 'role': 'reviewer'}])
        assert review['approval_member_id'] is None
        assert review['approval_role'] == 'reviewer'
    with TestCase().assertRaises(ValidationError):
        stage(approval_member_id='x' * 121)


def test_named_review_requires_eligible_current_member():
    for members in ([], [{'member_id': 'r', 'role': 'member'}]):
        with TestCase().assertRaises(HTTPException) as exc:
            validate_workflow_approval_targets([stage(approval_member_id='r')], members)
        assert exc.exception.status_code == 422
    for role in ('owner', 'manager', 'reviewer'):
        review = stage(approval_member_id='r', approval_role='manager')
        validate_workflow_approval_targets([review], [{'member_id': 'r', 'role': role}])
        assert review['approval_role'] == 'none'
        enforce_workflow_exit(None, 'p', 'REVIEW', 'r', [review])
        with TestCase().assertRaises(HTTPException) as exc:
            enforce_workflow_exit(None, 'p', 'REVIEW', 'other', [review])
        assert exc.exception.status_code == 403


def test_non_review_stage_keeps_project_member_target_but_role_must_exist():
    members = [{'member_id': 'dev', 'role': 'member'}]
    step = stage(key='DESIGN', approval_member_id='dev')
    validate_workflow_approval_targets([step], members)
    assert step['approval_member_id'] == 'dev'
    with TestCase().assertRaises(HTTPException) as exc:
        validate_workflow_approval_targets([stage(approval_role='reviewer')], members)
    assert exc.exception.status_code == 422


def test_template_does_not_export_or_accept_project_specific_approval_ids():
    steps = [stage(), stage(key='DONE', name='Done', order=2, next_keys=[])]
    normalized = validate_workflow_template_stages(steps)
    assert all('approval_member_id' not in item for item in normalized)
    steps[0]['approval_member_id'] = 'r'
    with TestCase().assertRaises(HTTPException) as exc:
        validate_workflow_template_stages(steps)
    assert exc.exception.status_code == 422
