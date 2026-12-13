"""Authenticated member password change API route."""
from fastapi import Header, HTTPException


def register_password_routes(app, conn, actor, require_member_actor, verify_password, hash_password, issue_member_token):
    @app.post('/api/v1/auth/change-password')
    def change_password(body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        current=str(body.get('current_password','')); new=str(body.get('new_password',''))
        if len(new)<12 or len(new)>256 or not current: raise HTTPException(422,'Password must be 12-256 characters')
        with conn() as c:
            row=c.execute("SELECT password_hash FROM members WHERE id=?",(a['id'],)).fetchone()
        if not row or not row['password_hash'] or not verify_password(current,row['password_hash']):
            raise HTTPException(401,'Current password is incorrect')
        with conn() as c: c.execute("UPDATE members SET password_hash=?,password_status='ACTIVE' WHERE id=?",(hash_password(new),a['id']))
        access_token=issue_member_token(a['id'])
        return {'changed':True,'access_token':access_token,'token_type':'bearer'}
