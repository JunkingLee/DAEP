from fastapi import HTTPException
from app.core.database.context import _service_ctx


def register_password_login_route(app, conn, verify_password, issue_member_token):
    @app.post('/api/v1/auth/login')
    def password_login(body:dict):
        username=str(body.get('username','')).strip().lower()
        password=str(body.get('password',''))
        if not username or len(username)>120 or not password:
            raise HTTPException(422,'Username and password are required')
        # Password login is anonymous: the ordinary runtime connection has no
        # authenticated tenant, so FORCE RLS hides even legitimately provisioned
        # accounts. Use the same trusted internal-service principal as OIDC
        # lookup; no caller-selected tenant or role participates in this query.
        reset = _service_ctx.set(True)
        try:
            with conn() as c:
                rows=c.execute("""SELECT id,name,password_hash FROM members
                    WHERE lower(username)=? AND password_status='ACTIVE' LIMIT 2 FOR UPDATE""",(username,)).fetchall()
                if len(rows)!=1 or not rows[0]['password_hash'] or not verify_password(password,rows[0]['password_hash']):
                    raise HTTPException(401,'Invalid username or password')
                row=rows[0]
                # Keep the account lock until issuance commits, including against
                # concurrent password-reset/disable. Other token issuers retain
                # their existing connection and transaction behavior.
                raw=issue_member_token(row['id'], connection=c)
            return {'access_token':raw,'token_type':'bearer','member_id':row['id'],'name':row['name']}
        finally:
            _service_ctx.reset(reset)
