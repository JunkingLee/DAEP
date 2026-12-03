            allow_multiple_agents,max_agents,collaboration_mode,policy_version,created_at,updated_at
            FROM agent_task_execution_policies WHERE id=?""",(policy['id'],)).fetchone()
        event(c,'agent.task_execution_policy.updated',a['id'],task_id,{
            'policy_id':policy['id'],'allow_multiple_agents':allow_multiple,
            'max_agents':max_agents,'policy_version':updated['policy_version']},
            tenant_override=task['project_tenant_id'])
        return _agent_policy_payload(updated)

@app.post('/api/v1/tasks/{task_id}/agent-grants')
def create_agent_task_grant(task_id:str, body:dict, authorization:str=Header(None)):
    a=actor(authorization)
    if a.get('actor_type') != 'MEMBER':
        raise HTTPException(403,'Member authentication required to authorize an Agent')
    agent_id=str(body.get('agent_id','')).strip()
    if not agent_id or len(agent_id)>120:
        raise HTTPException(422,'agent_id is required')
    permanent=body.get('permanent',False)
    if not isinstance(permanent,bool):
        raise HTTPException(422,'permanent must be a boolean')
    days=body.get('expires_in_days',30)
    if not permanent and (isinstance(days,bool) or not isinstance(days,int) or days<1 or days>90):
        raise HTTPException(422,'expires_in_days must be an integer between 1 and 90')
    requested=body.get('requested_scope')
    if requested is None:
        requested=['task.read','task.progress.report','task.blocked.report','task.artifact.submit']
    if not isinstance(requested,list) or not requested or len(requested)>len(AGENT_TASK_GRANT_SCOPES):
        raise HTTPException(422,'requested_scope must be a non-empty list of allowed task actions')
    if any(not isinstance(x,str) for x in requested) or len(set(requested))!=len(requested) or not set(requested).issubset(AGENT_TASK_GRANT_SCOPES):
        raise HTTPException(422,'requested_scope contains unsupported or duplicate actions')
    with conn() as c:
        begin_serialized_write(c)
        _lock_agent_policy_task(c,task_id)
        task=_grant_task_context(c,task_id,a)
        policy=_ensure_agent_task_policy(c,task,a['id'])