"""Shared project-membership change locking and Workflow approver safeguards."""

import json

from fastapi import HTTPException


def lock_project_role_changes(c, project_id):
    """Serialize membership and approval mutations in one project (PostgreSQL)."""
    # This still conflicts with other role writers while allowing foreign-key
    # KEY SHARE locks for concurrent task/Agent grants referencing the project.
    project = c.execute(
        'SELECT tenant_id,status FROM projects WHERE id=? FOR NO KEY UPDATE', (project_id,)
    ).fetchone()
    if not project:
        raise HTTPException(404, 'Project not found')
    if project['status'] == 'CLOSED':
        raise HTTPException(409, 'Project is closed')
    return project


def protect_workflow_approver(c, project_id, member_id, previous_role, *, removing=False):
    """Apply the same configured Workflow-approver protection to removal and role loss."""
    workflow = c.execute('SELECT config FROM project_workflows WHERE project_id=?', (project_id,)).fetchone()
    if not workflow:
        return
    try:
        config = json.loads(workflow['config'] or '{}')
    except (TypeError, ValueError):
        return
    for stage in config.get('stages', []):
        if not isinstance(stage, dict):
            continue
        if removing and stage.get('approval_member_id') == member_id:
            raise HTTPException(409, detail={
                'message': 'Cannot remove a project member who is directly configured as a Workflow approver',
                'member_id': member_id, 'stage_key': stage.get('key'),
            })
        if stage.get('approval_role') != previous_role:
            continue
        remaining = c.execute(
            'SELECT COUNT(*) AS n FROM project_members WHERE project_id=? AND role=? AND member_id<>?',
            (project_id, previous_role, member_id),
        ).fetchone()['n']
        if remaining == 0:
            operation = 'remove' if removing else 'change the role of'
            raise HTTPException(409, detail={
                'message': f'Cannot {operation} the last project member for a Workflow approval role',
                'member_id': member_id, 'stage_key': stage.get('key'), 'approval_role': previous_role,
            })
