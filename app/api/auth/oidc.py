"""OIDC browser authentication routes and one-time state lifecycle."""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Optional
from fastapi import Cookie, FastAPI, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse

def register_oidc_routes(app: FastAPI, *, conn, now, service_ctx):
    def _oidc_discovery():
        issuer=os.getenv('DAEP_OIDC_ISSUER','').rstrip('/')
        if not issuer: raise HTTPException(503,'OIDC is not configured')
        try:
            with urllib.request.urlopen(issuer+'/.well-known/openid-configuration',timeout=10) as r: return json.loads(r.read())
        except Exception as exc: raise HTTPException(503,f'OIDC discovery failed: {exc}')
    
    def _oidc_state_record():
        """Create one-time server-side OIDC state, nonce and PKCE verifier."""
        state=secrets.token_urlsafe(32)
        nonce=secrets.token_urlsafe(32)
        verifier=secrets.token_urlsafe(64)
        expires=datetime.fromtimestamp(time.time()+600,timezone.utc).isoformat()
        with conn() as c:
            c.execute('DELETE FROM oidc_states WHERE expires_at<=?',(now(),))
            c.execute('INSERT INTO oidc_states(state_hash,nonce,code_verifier,expires_at,created_at) VALUES(?,?,?,?,?)',
                      (hashlib.sha256(state.encode()).hexdigest(),nonce,verifier,expires,now()))
        return state,nonce,verifier
    
    def _verify_oidc_browser_state(state,cookie_state):
        if not cookie_state or not secrets.compare_digest(hashlib.sha256(cookie_state.encode()).digest(),hashlib.sha256(state.encode()).digest()):
            raise HTTPException(400,'OIDC browser state cookie mismatch')
    
    def _consume_oidc_state(state):
        if not state or len(state)>512: raise HTTPException(400,'Invalid OIDC state')
        digest=hashlib.sha256(state.encode()).hexdigest()
        with conn() as c:
            row=c.execute('SELECT nonce,code_verifier,expires_at FROM oidc_states WHERE state_hash=?',(digest,)).fetchone()
            if not row: raise HTTPException(400,'Invalid or already used OIDC state')
            c.execute('DELETE FROM oidc_states WHERE state_hash=?',(digest,))
        if row['expires_at'] <= now(): raise HTTPException(400,'Expired OIDC state')
        return row['nonce'],row['code_verifier']
    
    @app.get('/api/v1/auth/oidc/login')
    def oidc_login():
        if not (os.getenv('DAEP_OIDC_CLIENT_ID') and os.getenv('DAEP_OIDC_REDIRECT_URI')): raise HTTPException(503,'OIDC is not configured')
        d=_oidc_discovery(); state,nonce,verifier=_oidc_state_record()
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        params={'client_id':os.getenv('DAEP_OIDC_CLIENT_ID'),'response_type':'code','redirect_uri':os.getenv('DAEP_OIDC_REDIRECT_URI'),'scope':os.getenv('DAEP_OIDC_SCOPES','openid profile email'),'state':state,'nonce':nonce,'code_challenge':challenge,'code_challenge_method':'S256'}
        if os.getenv('DAEP_OIDC_AUDIENCE'): params['audience']=os.getenv('DAEP_OIDC_AUDIENCE')
        response=RedirectResponse(d['authorization_endpoint']+'?'+urllib.parse.urlencode(params),status_code=302)
        response.set_cookie('daep_oidc_state',state,max_age=600,httponly=True,secure=os.getenv('DAEP_OIDC_REDIRECT_URI','').startswith('https://'),samesite='lax',path='/api/v1/auth/oidc/callback')
        return response
    
    @app.get('/api/v1/auth/oidc/callback')
    def oidc_callback(code:str,state:str,daep_oidc_state:Optional[str]=Cookie(None)):
        client_id=os.getenv('DAEP_OIDC_CLIENT_ID',''); client_secret=os.getenv('DAEP_OIDC_CLIENT_SECRET','')
        redirect_uri=os.getenv('DAEP_OIDC_REDIRECT_URI','')
        if not client_id or not client_secret or not redirect_uri: raise HTTPException(503,'OIDC client is not configured')
        _verify_oidc_browser_state(state,daep_oidc_state)
        nonce,code_verifier=_consume_oidc_state(state); d=_oidc_discovery()
        form=urllib.parse.urlencode({'grant_type':'authorization_code','code':code,'redirect_uri':redirect_uri,'client_id':client_id,'client_secret':client_secret,'code_verifier':code_verifier}).encode()
        req=urllib.request.Request(d['token_endpoint'],data=form,method='POST',headers={'Content-Type':'application/x-www-form-urlencoded'})
        try:
            with urllib.request.urlopen(req,timeout=15) as r: tokens=json.loads(r.read())
        except Exception: raise HTTPException(502,'OIDC token exchange failed')
        id_token=tokens.get('id_token')
        if not id_token: raise HTTPException(502,'OIDC provider did not return an id_token')
        try:
            import jwt
            jwks_client=jwt.PyJWKClient(d['jwks_uri'],timeout=10)
            signing_key=jwks_client.get_signing_key_from_jwt(id_token).key
            claims=jwt.decode(id_token,signing_key,algorithms=['RS256','RS384','RS512','PS256','ES256'],audience=client_id,issuer=os.getenv('DAEP_OIDC_ISSUER').rstrip('/'),options={'require':['exp','iat','sub','iss','aud']})
            if not secrets.compare_digest(str(claims.get('nonce','')),nonce): raise ValueError('OIDC nonce mismatch')
            audiences=claims.get('aud',[])
            if isinstance(audiences,list) and len(audiences)>1 and claims.get('azp')!=client_id: raise ValueError('OIDC authorized party mismatch')
        except Exception: raise HTTPException(401,'OIDC ID token validation failed')
        subject=str(claims.get('sub','')); email=str(claims.get('email',''))
        if not subject: raise HTTPException(401,'OIDC subject is missing')
        created=now(); raw=uuid.uuid4().hex+uuid.uuid4().hex; digest=hashlib.sha256(raw.encode()).hexdigest()
        service_reset=_service_ctx.set(True)
        try:
            with conn() as c:
                row=c.execute('SELECT id FROM members WHERE oidc_subject=?',(subject,)).fetchone()
                if row:
                    c.execute("UPDATE members SET token=?,token_status='ACTIVE',token_created_at=?,token_revoked_at=NULL,oidc_email=? WHERE id=?",(digest,created,email,row['id']))
                    member_id=row['id']
                else:
                    if os.getenv('DAEP_OIDC_AUTO_PROVISION','false').lower()!='true': raise HTTPException(403,'OIDC identity is not provisioned')
                    member_id='mem_'+uuid.uuid4().hex[:12]; tenant_id=os.getenv('DAEP_OIDC_DEFAULT_TENANT','tenant-default'); name=str(claims.get('name') or email or subject)
                    if not c.execute("SELECT 1 FROM tenants WHERE id=? AND status='ACTIVE'",(tenant_id,)).fetchone(): raise HTTPException(403,'OIDC default tenant is unavailable')
                    oidc_role=os.getenv('DAEP_OIDC_DEFAULT_ROLE','developer')
                    if oidc_role not in ('developer','manager','reviewer'): oidc_role='developer'
                    c.execute("INSERT INTO members(id,name,role,token,created_at,tenant_id,token_status,token_created_at,oidc_subject,oidc_email) VALUES(?,?,?,?,?,?,?,?,?,?)",(member_id,name,oidc_role,digest,created,tenant_id,'ACTIVE',created,subject,email))
        finally:
            _service_ctx.reset(service_reset)
        response=JSONResponse({'member_id':member_id,'token':raw,'token_expires_at':None,'message':'OIDC authentication succeeded; store this API token securely. It is returned only once.'})
        response.delete_cookie('daep_oidc_state',path='/api/v1/auth/oidc/callback')
        return response
    
    @app.get('/api/v1/auth/oidc/config')
    def oidc_config():
        enabled=bool(os.getenv('DAEP_OIDC_ISSUER') and os.getenv('DAEP_OIDC_CLIENT_ID') and os.getenv('DAEP_OIDC_REDIRECT_URI'))
        return {'enabled':enabled,'issuer':os.getenv('DAEP_OIDC_ISSUER',''),'client_id':os.getenv('DAEP_OIDC_CLIENT_ID',''),'redirect_uri':os.getenv('DAEP_OIDC_REDIRECT_URI',''),'scopes':os.getenv('DAEP_OIDC_SCOPES','openid profile email')}

    # Expose the state helpers for existing internal callers and focused tests.
    return {
        '_oidc_state_record': _oidc_state_record,
        '_verify_oidc_browser_state': _verify_oidc_browser_state,
        '_consume_oidc_state': _consume_oidc_state,
    }
