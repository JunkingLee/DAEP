"""Workflow configuration, template, and governance-gate API routes."""
from __future__ import annotations
import json
import re
import uuid
from app.workflow.runtime.versions import publish_version
from app.workflow.engine.governance import SYSTEM_GOVERNANCE_GATES, project_gate_roles_valid, validated_project_gate_roles
from fastapi import Header, HTTPException
from app.core.schemas import WorkflowConfigIn, WorkflowTemplateCreateIn, WorkflowTemplateUpdateIn, GateConfigIn

def register_workflow_configuration_routes(app, conn, actor, require_member_actor, require_project_access, now,
                                            is_admin, project_role, validate_workflow_node_config, default_project_workflow, event):
    @app.post("/api/v1/projects/{pid}/workflow-versions")
    def publish_workflow(pid: str, body: WorkflowConfigIn, authorization: str = Header(None)):
        member = actor(authorization)
        require_member_actor(member)
        with conn() as c:
            require_project_access(c, pid, member, write=True)
            version = publish_version(c, pid, member["id"], body.stages, now(), event)
            version["stages"] = json.loads(version.pop("snapshot_json"))
            return version

    @app.get("/api/v1/projects/{pid}/workflow-versions")
    def workflow_versions(pid: str, authorization: str = Header(None)):
        member = actor(authorization)
        require_member_actor(member)
        with conn() as c:
            require_project_access(c, pid, member)
            rows = c.execute("""SELECT v.* FROM workflow_versions v JOIN projects p
                ON p.id=v.project_id AND p.tenant_id=v.tenant_id
                WHERE v.project_id=? ORDER BY v.version_number DESC""", (pid,)).fetchall()
            items = [dict(row) for row in rows]
            for item in items:
                item["stages"] = json.loads(item.pop("snapshot_json"))
            return {"items": items}

    @app.get('/api/v1/projects/{pid}/workflow')
    def get_project_workflow(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            row=c.execute('SELECT config,updated_by,updated_at FROM project_workflows WHERE project_id=?',(pid,)).fetchone()
            cfg=json.loads(row['config']) if row else json.loads(json.dumps(default_project_workflow))
            for stage in cfg.get('stages',[]):
                try:
                    stage['node_config']=validate_workflow_node_config(stage.get('key',''),stage.get('node_config'))
                except (ValueError, TypeError) as exc:
                    raise HTTPException(500,detail={'message':'Stored Workflow node configuration is invalid','stage_key':stage.get('key')}) from exc
            if row: return {'project_id':pid,'config':cfg,'updated_by':row['updated_by'],'updated_at':row['updated_at']}
            return {'project_id':pid,'config':cfg,'source':'system-default'}

    @app.put('/api/v1/projects/{pid}/workflow')
    def set_project_workflow(pid:str,b:WorkflowConfigIn,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            if not (is_admin(a) or project_role(c,pid,a) in ('owner','manager')): raise HTTPException(403,'Project manager or platform administrator required')
            stages=sorted([x.model_dump(exclude_none=True) for x in b.stages],key=lambda x:x['order'])
            if not any(str(x.get('key','')).upper()=='REVIEW' for x in stages):
                raise HTTPException(422,'System governance requires a REVIEW stage')
            for stage in stages:
                run_status=stage.get('run_status')
                if run_status is not None and run_status not in ('ACTIVE','COMPLETED','CANCELLED'):
                    raise HTTPException(422,detail={'message':'Invalid Workflow Run lifecycle status','stage_key':stage.get('key')})
            if [x['order'] for x in stages] != list(range(1,len(stages)+1)): raise HTTPException(422,'Stage order must be contiguous from 1')
            if len({x['key'] for x in stages}) != len(stages): raise HTTPException(422,'Stage keys must be unique')
            project_members=c.execute('SELECT member_id,role FROM project_members WHERE project_id=?',(pid,)).fetchall()
            project_member_ids={row['member_id'] for row in project_members}
            project_role_counts={}
            for row in project_members:
                project_role_counts[row['role']]=project_role_counts.get(row['role'],0)+1
            for stage in stages:
                approval_role=stage.get('approval_role','none')
                approval_member_id=stage.get('approval_member_id')
                if approval_member_id:
                    if approval_member_id not in project_member_ids:
                        raise HTTPException(422,detail={'message':'Workflow approver must be a current human member of the project','stage_key':stage['key'],'approval_member_id':approval_member_id})
                    stage['approval_role']='none'
                elif approval_role!='none' and project_role_counts.get(approval_role,0)==0 and not is_admin(a):
                    raise HTTPException(422,detail={'message':'Workflow approval role must have at least one current human member in the project','stage_key':stage['key'],'approval_role':approval_role})
            stage_keys={x['key'] for x in stages}
            for index,stage in enumerate(stages):
                try:
                    stage['node_config']=validate_workflow_node_config(stage['key'],stage.get('node_config'))
                except (ValueError, TypeError) as exc:
                    raise HTTPException(422,detail={'message':'Invalid Workflow node configuration','stage_key':stage['key'],'errors':str(exc)}) from exc
                raw_next=list(dict.fromkeys(str(x).strip().upper() for x in stage.get('next_keys',[])))
                unknown=[x for x in raw_next if x not in stage_keys]
                if unknown: raise HTTPException(422,detail={'message':'Workflow transition targets must reference configured stages','stage':stage['key'],'unknown_targets':unknown})
                if 'next_keys' not in stage or not raw_next:
                    raw_next=[stages[index+1]['key']] if index+1<len(stages) else []
                stage['next_keys']=raw_next
            cfg={'enabled':b.enabled,'stages':stages}; stamp=now(); tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()['tenant_id']
            c.execute('INSERT INTO project_workflows(project_id,tenant_id,config,updated_by,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET config=excluded.config,updated_by=excluded.updated_by,updated_at=excluded.updated_at',(pid,tenant,json.dumps(cfg),a['id'],stamp))
            event(c,'project.workflow.updated',a['id'],None,{'project_id':pid,'config':cfg},tenant_override=tenant)
            return {'project_id':pid,'config':cfg,'updated_by':a['id'],'updated_at':stamp}

    def validate_workflow_template_stages(stages):
        if not isinstance(stages,list) or not 2<=len(stages)<=30:
            raise HTTPException(422,'Workflow template must contain 2 to 30 stages')
        normalized=[]
        for index,raw in enumerate(stages,1):
            if not isinstance(raw,dict):
                raise HTTPException(422,'Workflow template stage must be an object')
            key=str(raw.get('key') or '').strip().upper()
            name=str(raw.get('name') or '').strip()
            role=str(raw.get('approval_role') or 'none').strip().lower()
            sla=raw.get('sla_seconds')
            order=raw.get('order',index)
            next_keys=raw.get('next_keys',[])
            if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,39}',key):
                raise HTTPException(422,detail={'message':'Invalid Workflow stage key','stage_key':key})
            if not name or len(name)>120:
                raise HTTPException(422,detail={'message':'Workflow stage name is required','stage_key':key})
            if role not in ('none','owner','manager','reviewer'):
                raise HTTPException(422,detail={'message':'Invalid Workflow approval role','stage_key':key})
            if isinstance(order,bool) or not isinstance(order,int) or order!=index:
                raise HTTPException(422,'Workflow stage order must be contiguous from 1')
            if sla is not None and (isinstance(sla,bool) or not isinstance(sla,int) or not 300<=sla<=2592000):
                raise HTTPException(422,detail={'message':'Workflow SLA must be between 5 minutes and 30 days','stage_key':key})
            if not isinstance(next_keys,list) or len(next_keys)>30 or any(not isinstance(x,str) for x in next_keys):
                raise HTTPException(422,detail={'message':'Invalid Workflow transition targets','stage_key':key})
            try:
                node_config=validate_workflow_node_config(key,raw.get('node_config'))
            except (ValueError, TypeError) as exc:
                raise HTTPException(422,detail={'message':'Invalid Workflow node configuration','stage_key':key,'errors':str(exc)}) from exc
            approval_member_id=raw.get('approval_member_id')
            if approval_member_id is not None:
                approval_member_id=str(approval_member_id).strip() or None
            if approval_member_id:
                raise HTTPException(422,'Workflow templates cannot bind an approval person; configure the approver on the project Workflow')
            normalized_stage={'key':key,'name':name,'order':index,'approval_role':role,
                              'sla_seconds':sla,'next_keys':list(dict.fromkeys(x.strip().upper() for x in next_keys if x.strip()))}
            run_status=raw.get('run_status')
            if run_status is not None:
                run_status=str(run_status).upper()
                if run_status not in ('ACTIVE','COMPLETED','CANCELLED'):
                    raise HTTPException(422,detail={'message':'Invalid Workflow Run lifecycle status','stage_key':key})
                normalized_stage['run_status']=run_status
            # Keep schema-v1 exports byte-for-byte compatible for legacy stages; persist
            # node_config only when the author explicitly supplied node configuration.
            if raw.get('node_config'):
                normalized_stage['node_config']=node_config
            normalized.append(normalized_stage)
        keys=[x['key'] for x in normalized]
        if len(set(keys))!=len(keys):
            raise HTTPException(422,'Workflow stage keys must be unique')
        if keys.count('REVIEW')!=1 or keys.count('DONE')!=1:
            raise HTTPException(422,'Workflow templates must preserve exactly one REVIEW and DONE stage')
        key_set=set(keys)
        for stage in normalized:
            unknown=[x for x in stage['next_keys'] if x not in key_set]
            if unknown:
                raise HTTPException(422,detail={'message':'Workflow transition target does not exist','stage_key':stage['key'],'unknown_targets':unknown})
            if stage['key']=='DONE' and stage['next_keys']:
                raise HTTPException(422,'DONE must remain a terminal stage')
            if stage['key']!='DONE' and not stage['next_keys']:
                raise HTTPException(422,detail={'message':'Every non-terminal stage requires an explicit next stage','stage_key':stage['key']})
        return normalized


    def workflow_template_access(row,a,write=False):
        if not row or row['deleted_at'] is not None:
            raise HTTPException(404,'Workflow template not found')
        if row['tenant_id']!=a.get('tenant_id','tenant-default') and not is_admin(a):
            raise HTTPException(404,'Workflow template not found')
        if write and row['owner_member_id']!=a['id'] and not is_admin(a):
            raise HTTPException(403,'Only the template owner or platform administrator may modify this template')
        if not write and row['visibility']=='PRIVATE' and row['owner_member_id']!=a['id'] and not is_admin(a):
            raise HTTPException(404,'Workflow template not found')


    @app.get('/api/v1/workflow-templates')
    def list_workflow_templates(authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a)
        with conn() as c:
            rows=c.execute("SELECT * FROM workflow_templates WHERE tenant_id=? AND deleted_at IS NULL AND (visibility='TENANT' OR owner_member_id=? OR ?) ORDER BY updated_at DESC,id",
                           (a['tenant_id'],a['id'],bool(is_admin(a)))).fetchall()
            return {'items':[{'id':r['id'],'name':r['name'],'description':r['description'],'category':r['category'],
                              'visibility':r['visibility'],'schema_version':r['schema_version'],'template_version':r['template_version'],
                              'owner_member_id':r['owner_member_id'],'created_at':r['created_at'],'updated_at':r['updated_at']} for r in rows]}


    @app.post('/api/v1/workflow-templates')
    def create_workflow_template(b:WorkflowTemplateCreateIn,authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a)
        name=b.name.strip();category=b.category.strip().lower()
        if not name or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}',category):
            raise HTTPException(422,'Template name and category are invalid')
        if b.visibility not in ('PRIVATE','TENANT'):
            raise HTTPException(422,'Workflow template visibility must be PRIVATE or TENANT')
        if b.visibility=='TENANT' and not (is_admin(a) or a.get('role')=='manager'):
            raise HTTPException(403,'Tenant-wide templates require a manager or platform administrator')
        stages=validate_workflow_template_stages([x.model_dump() for x in b.stages])
        template_id='wft_'+uuid.uuid4().hex
        stamp=now();payload=json.dumps({'stages':stages},separators=(',',':'),sort_keys=True)
        with conn() as c:
            c.execute('INSERT INTO workflow_templates(id,tenant_id,owner_member_id,name,description,category,visibility,schema_version,template_version,payload,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                      (template_id,a['tenant_id'],a['id'],name,b.description.strip(),category,b.visibility,1,1,payload,stamp,stamp))
            event(c,'workflow.template.created',a['id'],None,{'template_id':template_id,'visibility':b.visibility,'template_version':1},tenant_override=a['tenant_id'])
        return {'id':template_id,'name':name,'description':b.description.strip(),'category':category,'visibility':b.visibility,
                'schema_version':1,'template_version':1,'stages':stages,'created_at':stamp,'updated_at':stamp}


    @app.get('/api/v1/workflow-templates/{template_id}')
    def get_workflow_template(template_id:str,authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a)
        with conn() as c:
            row=c.execute('SELECT * FROM workflow_templates WHERE id=?',(template_id,)).fetchone()
            workflow_template_access(row,a)
            return {'id':row['id'],'name':row['name'],'description':row['description'],'category':row['category'],
                    'visibility':row['visibility'],'schema_version':row['schema_version'],'template_version':row['template_version'],
                    'stages':json.loads(row['payload'])['stages'],'owner_member_id':row['owner_member_id'],
                    'created_at':row['created_at'],'updated_at':row['updated_at']}


    @app.put('/api/v1/workflow-templates/{template_id}')
    def update_workflow_template(template_id:str,b:WorkflowTemplateUpdateIn,authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a)
        name=b.name.strip();category=b.category.strip().lower()
        if not name or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}',category):
            raise HTTPException(422,'Template name and category are invalid')
        if b.visibility not in ('PRIVATE','TENANT'):
            raise HTTPException(422,'Workflow template visibility must be PRIVATE or TENANT')
        if b.visibility=='TENANT' and not (is_admin(a) or a.get('role')=='manager'):
            raise HTTPException(403,'Tenant-wide templates require a manager or platform administrator')
        stages=validate_workflow_template_stages([x.model_dump() for x in b.stages])
        stamp=now();payload=json.dumps({'stages':stages},separators=(',',':'),sort_keys=True)
        with conn() as c:
            row=c.execute('SELECT * FROM workflow_templates WHERE id=?',(template_id,)).fetchone()
            workflow_template_access(row,a,write=True)
            if row['template_version']!=b.expected_version:
                raise HTTPException(409,detail={'message':'Workflow template was updated by another user','current_version':row['template_version']})
            version=row['template_version']+1
            c.execute('UPDATE workflow_templates SET name=?,description=?,category=?,visibility=?,template_version=?,payload=?,updated_at=? WHERE id=?',
                      (name,b.description.strip(),category,b.visibility,version,payload,stamp,template_id))
            event(c,'workflow.template.updated',a['id'],None,{'template_id':template_id,'template_version':version},tenant_override=a['tenant_id'])
        return {'id':template_id,'name':name,'description':b.description.strip(),'category':category,'visibility':b.visibility,
                'schema_version':1,'template_version':version,'stages':stages,'updated_at':stamp}


    @app.delete('/api/v1/workflow-templates/{template_id}')
    def delete_workflow_template(template_id:str,authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a);stamp=now()
        with conn() as c:
            row=c.execute('SELECT * FROM workflow_templates WHERE id=?',(template_id,)).fetchone()
            workflow_template_access(row,a,write=True)
            c.execute('UPDATE workflow_templates SET deleted_at=?,updated_at=? WHERE id=?',(stamp,stamp,template_id))
            event(c,'workflow.template.deleted',a['id'],None,{'template_id':template_id,'template_version':row['template_version']},tenant_override=a['tenant_id'])
        return {'id':template_id,'deleted':True,'deleted_at':stamp}


    @app.get('/api/v1/workflow-templates/{template_id}/export')
    def export_workflow_template(template_id:str,authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a)
        with conn() as c:
            row=c.execute('SELECT * FROM workflow_templates WHERE id=?',(template_id,)).fetchone()
            workflow_template_access(row,a)
            return {'format':'daep.workflow-template','schema_version':1,'template_version':row['template_version'],
                    'template':{'name':row['name'],'description':row['description'],'category':row['category'],
                                'stages':json.loads(row['payload'])['stages']}}


    @app.post('/api/v1/workflow-templates/import')
    def import_workflow_template(body:dict,authorization:str=Header(None)):
        a=actor(authorization);require_member_actor(a)
        if set(body)!={'format','schema_version','template_version','template'} or body.get('format')!='daep.workflow-template' or body.get('schema_version')!=1:
            raise HTTPException(422,'Unsupported Workflow template export format or schema version')
        template=body.get('template')
        if not isinstance(template,dict) or set(template)-{'name','description','category','stages'}:
            raise HTTPException(422,'Invalid Workflow template import payload')
        try:
            request=WorkflowTemplateCreateIn.model_validate({**template,'visibility':'PRIVATE'})
        except Exception as exc:
            raise HTTPException(422,'Invalid Workflow template metadata or stages') from exc
        return create_workflow_template(request,authorization)


    @app.get('/api/v1/projects/{pid}/gates')
    def get_project_gates(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            rows=c.execute("SELECT gate_key,config,updated_by,updated_at FROM project_gates WHERE project_id=? AND gate_key<>'ARTIFACT_QUALITY' ORDER BY gate_key",(pid,)).fetchall()
            items={r['gate_key']:{'config':json.loads(r['config']),'updated_by':r['updated_by'],'updated_at':r['updated_at']} for r in rows}
            for item in items.values():
                item['configuration_requires_review'] = not project_gate_roles_valid(item['config'])
            # These keys always use immutable system policy, even if imported
            # history contains a stale row. Never display that row as editable.
            for key, config in SYSTEM_GOVERNANCE_GATES.items():
                items[key] = {'config': config, 'system_locked': True, 'configuration_requires_review': False,
                              'stored_legacy_config_ignored': key in items and items[key]['config'] != config}
            return {'project_id':pid,'gates':items}

    @app.put('/api/v1/projects/{pid}/gates/{gate_key}')
    def set_project_gate(pid:str,gate_key:str,b:GateConfigIn,authorization:str=Header(None)):
        a=actor(authorization)
        if gate_key in ('REVIEW_REQUIRED','DELIVERY_EVIDENCE'): raise HTTPException(409,'System governance gate cannot be disabled or weakened')
        if gate_key=='ARTIFACT_QUALITY': raise HTTPException(409,'Use the project quality-policy endpoint to change artifact quality rules')
        if not re.fullmatch(r'[A-Z0-9_]{2,60}',gate_key): raise HTTPException(422,'Invalid gate key')
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            if not (is_admin(a) or project_role(c,pid,a) in ('owner','manager')): raise HTTPException(403,'Project manager or platform administrator required')
            cfg=b.model_dump(); cfg['applies_to']=cfg.get('applies_to') or 'DONE'
            repair_requested=cfg.pop('repair_legacy_roles')
            expected_legacy=cfg.pop('expected_legacy_config')
            validated_project_gate_roles(cfg, gate_key, configuring=True)
            previous=c.execute('SELECT config FROM project_gates WHERE project_id=? AND gate_key=? FOR UPDATE',
                               (pid,gate_key)).fetchone()
            old=json.loads(previous['config']) if previous else None
            legacy_repair=old is not None and not project_gate_roles_valid(old)
            if legacy_repair or repair_requested:
                # Explicit compare-and-swap of the original invalid configuration
                # under the row lock. A stale repair cannot overwrite a valid
                # gate or new conditions saved by someone else.
                conditions={'enabled':True,'applies_to':'DONE','required_evidence':False,'required_all_tasks_done':False}
                if (not legacy_repair or not repair_requested or expected_legacy != old
                        or not cfg['required_roles']
                        or any(cfg[key]!=old.get(key,default) for key,default in conditions.items())):
                    raise HTTPException(409,detail={
                        'code':'LEGACY_GATE_REPAIR_REQUIRED',
                        'message':'Repair legacy gate roles without changing other gate conditions; refresh the configuration',
                        'gate_key':gate_key,
                    })
                # No normalization or loss of historical non-role metadata.
                cfg={**old,'required_roles':cfg['required_roles']}
            stamp=now(); tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()['tenant_id']
            c.execute('INSERT INTO project_gates(project_id,gate_key,tenant_id,config,updated_by,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(project_id,gate_key) DO UPDATE SET config=excluded.config,updated_by=excluded.updated_by,updated_at=excluded.updated_at',(pid,gate_key,tenant,json.dumps(cfg),a['id'],stamp))
            payload={'project_id':pid,'gate_key':gate_key,'config':cfg}
            if legacy_repair: payload.update(legacy_config_repaired=True,legacy_required_roles_before=old.get('required_roles'))
            event(c,'project.gate.updated',a['id'],None,payload,tenant_override=tenant)
            return {'project_id':pid,'gate_key':gate_key,'config':cfg,'updated_at':stamp}
