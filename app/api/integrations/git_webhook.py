import os, hmac, hashlib, secrets
from fastapi import Header, HTTPException, Request

def register_git_webhook_route(app, conn, event, service_ctx, tenant_ctx, admin_ctx):
    @app.post('/api/v1/integrations/git/webhook')
    async def git_webhook(request:Request, body:dict, x_daep_webhook_secret:str=Header('',alias='X-DAEP-Webhook-Secret'), x_daep_tenant_id:str=Header('',alias='X-DAEP-Tenant-ID'), x_daep_provider:str=Header('',alias='X-DAEP-Provider'), x_github_event:str=Header('',alias='X-GitHub-Event'), x_github_delivery:str=Header('',alias='X-GitHub-Delivery'), x_hub_signature_256:str=Header('',alias='X-Hub-Signature-256'), x_gitlab_event:str=Header('',alias='X-Gitlab-Event'), x_gitlab_event_uuid:str=Header('',alias='X-Gitlab-Event-UUID'), x_gitlab_token:str=Header('',alias='X-Gitlab-Token')):
        raw=await request.body()
        provider=(x_daep_provider or ('github' if x_github_event or x_hub_signature_256 else 'gitlab' if x_gitlab_event or x_gitlab_token else 'generic')).lower()
        if provider not in ('github','gitlab','generic'): raise HTTPException(422,'Unsupported Git provider')
        if provider=='github':
            expected=os.getenv('DAEP_GITHUB_WEBHOOK_SECRET') or os.getenv('DAEP_GIT_WEBHOOK_SECRET','')
            if not expected or not x_hub_signature_256 or not x_hub_signature_256.startswith('sha256='): raise HTTPException(401,'GitHub webhook signature is required')
            supplied=x_hub_signature_256.split('=',1)[1]
            actual=hmac.new(expected.encode(),raw,hashlib.sha256).hexdigest()
            if not hmac.compare_digest(actual,supplied): raise HTTPException(401,'Invalid GitHub webhook signature')
            delivery=x_github_delivery
        elif provider=='gitlab':
            expected=os.getenv('DAEP_GITLAB_WEBHOOK_SECRET') or os.getenv('DAEP_GIT_WEBHOOK_SECRET','')
            if not expected or not x_gitlab_token or not secrets.compare_digest(hashlib.sha256(x_gitlab_token.encode()).digest(),hashlib.sha256(expected.encode()).digest()): raise HTTPException(401,'Invalid GitLab webhook token')
            delivery=x_gitlab_event_uuid
        else:
            expected=os.getenv('DAEP_GIT_WEBHOOK_SECRET','')
            if not expected or not x_daep_webhook_secret or not secrets.compare_digest(hashlib.sha256(x_daep_webhook_secret.encode()).digest(),hashlib.sha256(expected.encode()).digest()): raise HTTPException(401,'Invalid webhook secret')
            delivery=request.headers.get('X-DAEP-Delivery','')
        if delivery and len(delivery)>200: raise HTTPException(422,'Webhook delivery id is too long')
        event_type=str(body.get('event_type') or body.get('action') or x_github_event or x_gitlab_event or 'push')[:80]
        task_id=body.get('task_id'); commit=body.get('after') or body.get('commit_sha')
        service_reset=service_ctx.set(True)
        try:
            with conn() as c:
                if task_id:
                    row=c.execute('SELECT p.tenant_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE t.id=?',(task_id,)).fetchone()
                    if not row: raise HTTPException(404,'Task not found')
                    tenant_id=row['tenant_id']
                else:
                    tenant_id=str(x_daep_tenant_id or body.get('tenant_id') or '').strip()
                    if not tenant_id: raise HTTPException(422,'X-DAEP-Tenant-ID is required when task_id is absent')
                    if not c.execute("SELECT 1 FROM tenants WHERE id=? AND status='ACTIVE'",(tenant_id,)).fetchone(): raise HTTPException(404,'Tenant not found or inactive')
            tenant_ctx.set(tenant_id); admin_ctx.set(False)
            service_ctx.reset(service_reset); service_reset=service_ctx.set(False)
            with conn() as c:
                eid=event(c,'git.webhook.received',None,task_id,{'provider':provider,'delivery_id':delivery,'event_type':event_type,'commit_sha':commit,'payload':body},key=(f'git:{provider}:{delivery}' if delivery else None),tenant_override=tenant_id)
            return {'accepted':True,'event_id':eid,'event_type':event_type,'commit_sha':commit,'tenant_id':tenant_id,'provider':provider,'delivery_id':delivery}
        finally:
            service_ctx.reset(service_reset)
