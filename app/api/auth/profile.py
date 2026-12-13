"""Authenticated member profile API routes."""
import re
from fastapi import Header, HTTPException


def register_profile_routes(app, conn, actor, require_member_actor, event):
    @app.patch('/api/v1/me')
    def update_me(body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        name=str(body.get('name','')).strip()
        username=str(body.get('username','')).strip().lower()
        if not name or len(name)>120: raise HTTPException(422,'Name is required and must be at most 120 characters')
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{1,119}',username): raise HTTPException(422,'Invalid username')
        with conn() as c:
            conflict=c.execute('SELECT id FROM members WHERE lower(username)=? AND id<>?',(username,a['id'])).fetchone()
            if conflict: raise HTTPException(409,'Username already exists')
            c.execute('UPDATE members SET name=?,username=? WHERE id=?',(name,username,a['id']))
            event(c,'member.profile.updated',a['id'],None,{'member_id':a['id'],'name':name,'username':username},tenant_override=a.get('tenant_id','tenant-default'))
        return {'id':a['id'],'name':name,'username':username,'role':a['role']}

    @app.get('/api/v1/me')
    def me(authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        with conn() as c:
            row=c.execute('SELECT username FROM members WHERE id=?',(a['id'],)).fetchone()
        return {k:a[k] for k in ('id','name','role')} | {'username': row['username'] if row else None}
