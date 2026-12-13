"""Project-local Agent presence and capability discovery API routes."""

import json
import time
import uuid
from datetime import datetime, timezone

from fastapi import Header, HTTPException


def register_project_agent_presence_routes(
    app, conn, actor, require_project_access, event, now, AgentPresenceIn,
):
    @app.post('/api/v1/projects/{pid}/agents/register')
    def register_project_agent(pid:str,b:AgentPresenceIn,authorization:str=Header(None)):
        a=actor(authorization)
        agent_name=b.agent_name.strip()
        if not agent_name: raise HTTPException(422,'agent_name must not be blank')
        clean_caps=sorted({str(x).strip().lower() for x in b.capabilities if str(x).strip()})
        clean_protocols=sorted({str(x).strip().lower() for x in b.protocols if str(x).strip()})
        if any(len(x)>80 for x in clean_caps) or any(len(x)>40 for x in clean_protocols):
            raise HTTPException(422,'Capability or protocol identifier is too long')
        if not clean_protocols: raise HTTPException(422,'At least one protocol is required')
        if len(json.dumps(b.metadata))>4000: raise HTTPException(422,'Agent metadata exceeds 4000 bytes')
        with conn() as c:
            require_project_access(c,pid,a)
            tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()['tenant_id']
            existing=c.execute('SELECT id,created_at FROM project_agents WHERE project_id=? AND member_id=? AND agent_name=?',(pid,a['id'],agent_name)).fetchone()
            aid=existing['id'] if existing else 'agt_'+uuid.uuid4().hex
            created=existing['created_at'] if existing else now()
            stamp=now()
            c.execute("""INSERT INTO project_agents(id,project_id,member_id,tenant_id,agent_name,capabilities,protocols,status,metadata,last_seen,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(project_id,member_id,agent_name) DO UPDATE SET capabilities=excluded.capabilities,protocols=excluded.protocols,status=excluded.status,metadata=excluded.metadata,last_seen=excluded.last_seen,updated_at=excluded.updated_at""",
            (aid,pid,a['id'],tenant,agent_name,json.dumps(clean_caps),json.dumps(clean_protocols),b.status,json.dumps(b.metadata),stamp,created,stamp))
            event(c,'agent.presence.updated',a['id'],None,{'project_id':pid,'agent_id':aid,'agent_name':agent_name,'status':b.status},tenant_override=tenant)
        return {'id':aid,'project_id':pid,'member_id':a['id'],'agent_name':b.agent_name.strip(),'status':b.status,'capabilities':clean_caps,'protocols':clean_protocols,'last_seen':stamp}
    
    @app.post('/api/v1/projects/{pid}/agents/heartbeat')
    def heartbeat_project_agent(pid:str,body:dict,authorization:str=Header(None)):
        a=actor(authorization); name=str(body.get('agent_name','')).strip()
        if not name or len(name)>120: raise HTTPException(422,'agent_name is required (max 120)')
        status=str(body.get('status','AVAILABLE')).upper()
        if status not in ('AVAILABLE','BUSY','OFFLINE'): raise HTTPException(422,'Invalid agent status')
        with conn() as c:
            require_project_access(c,pid,a)
            previous=c.execute('SELECT id,status FROM project_agents WHERE project_id=? AND member_id=? AND agent_name=?',(pid,a['id'],name)).fetchone()
            if not previous: raise HTTPException(404,'Agent registration not found; register the agent first')
            stamp=now()
            c.execute('UPDATE project_agents SET status=?,last_seen=?,updated_at=? WHERE id=?',(status,stamp,stamp,previous['id']))
            if previous['status'] != status:
                event(c,'agent.presence.changed',a['id'],None,{'project_id':pid,'agent_id':previous['id'],'status':status})
        return {'id':previous['id'],'status':status,'last_seen':stamp}
    
    @app.get('/api/v1/projects/{pid}/agents')
    def discover_project_agents(pid:str,authorization:str=Header(None),capability:str='',protocol:str=''):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            rows=c.execute("SELECT pa.*,m.name AS member_name FROM project_agents pa JOIN members m ON m.id=pa.member_id WHERE pa.project_id=? ORDER BY pa.agent_name,pa.member_id",(pid,)).fetchall()
            cutoff=datetime.fromtimestamp(time.time()-120,timezone.utc).isoformat()
            items=[]
            for raw in rows:
                row=dict(raw)
                caps=json.loads(row['capabilities'] or '[]'); protocols=json.loads(row['protocols'] or '[]')
                live=row['status']!='OFFLINE' and row['last_seen']>=cutoff
                if capability and capability.lower() not in caps: continue
                if protocol and protocol.lower() not in protocols: continue
                items.append({'id':row['id'],'member_id':row['member_id'],'member_name':row['member_name'],'agent_name':row['agent_name'],'capabilities':caps,'protocols':protocols,'status':row['status'] if live else 'OFFLINE','last_seen':row['last_seen'],'metadata':json.loads(row['metadata'] or '{}')})
            return {'items':items,'count':len(items),'presence_ttl_seconds':120}
    
    @app.get('/api/v1/projects/{pid}/agent-matches')
    def recommend_project_agents(pid:str,required_capabilities:str='',protocol:str='mcp',authorization:str=Header(None)):
        """Rank project-local Agent registrations without assigning work or invoking a Runtime."""
        a=actor(authorization)
        requested=[x.strip().casefold() for x in required_capabilities.split(',') if x.strip()]
        if len(requested)>50 or any(len(x)>120 for x in requested):
            raise HTTPException(422,'At most 50 required capabilities are allowed; each must be at most 120 characters')
        requested=list(dict.fromkeys(requested))
        requested_protocol=protocol.strip().casefold()
        if not requested_protocol or len(requested_protocol)>40:
            raise HTTPException(422,'protocol must contain 1 to 40 characters')
        with conn() as c:
            require_project_access(c,pid,a)
            rows=c.execute("""SELECT pa.*,m.name AS member_name FROM project_agents pa
                JOIN members m ON m.id=pa.member_id WHERE pa.project_id=?""",(pid,)).fetchall()
            cutoff=datetime.fromtimestamp(time.time()-120,timezone.utc).isoformat()
            items=[]
            for raw in rows:
                row=dict(raw)
                caps=sorted({str(x).strip().casefold() for x in json.loads(row['capabilities'] or '[]') if str(x).strip()})
                protocols=sorted({str(x).strip().casefold() for x in json.loads(row['protocols'] or '[]') if str(x).strip()})
                matched=[x for x in requested if x in caps]
                missing=[x for x in requested if x not in caps]
                live=row['status']!='OFFLINE' and row['last_seen']>=cutoff
                protocol_match=requested_protocol in protocols
                available=live and row['status']=='AVAILABLE'
                items.append({'id':row['id'],'member_id':row['member_id'],'member_name':row['member_name'],
                    'agent_name':row['agent_name'],'capabilities':caps,'protocols':protocols,
                    'presence_status':row['status'] if live else 'OFFLINE','last_seen':row['last_seen'],
                    'matched_capabilities':matched,'missing_capabilities':missing,
                    'match_count':len(matched),'required_count':len(requested),
                    'protocol_match':protocol_match,'eligible':not missing and protocol_match and available,
                    'availability_reason':('AVAILABLE' if available else ('BUSY' if live and row['status']=='BUSY' else 'OFFLINE_OR_STALE')),
                    'match_score':round(100*len(matched)/len(requested)) if requested else (100 if protocol_match else 0)})
            items.sort(key=lambda x:(not x['eligible'],bool(x['missing_capabilities']),not x['protocol_match'],
                -x['match_count'],x['availability_reason']!='AVAILABLE',x['member_name'].casefold(),x['agent_name'].casefold()))
            return {'project_id':pid,'required_capabilities':requested,'protocol':requested_protocol,
                'items':items,'count':len(items),'eligible_count':sum(1 for x in items if x['eligible']),
                'recommendation_only':True,'runtime_controlled':False}
