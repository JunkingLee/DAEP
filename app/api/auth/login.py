from fastapi import HTTPException

def register_password_login_route(app, conn, verify_password, issue_member_token):
    @app.post('/api/v1/auth/login')
    def password_login(body:dict):
        username=str(body.get('username','')).strip().lower()
        password=str(body.get('password',''))
        if not username or len(username)>120 or not password:
            raise HTTPException(422,'Username and password are required')
        with conn() as c:
            row=c.execute("SELECT * FROM members WHERE lower(username)=? AND password_status='ACTIVE'",(username,)).fetchone()
        if not row or not row['password_hash'] or not verify_password(password,row['password_hash']):
            raise HTTPException(401,'Invalid username or password')
        raw=issue_member_token(row['id'])
        return {'access_token':raw,'token_type':'bearer','member_id':row['id'],'name':row['name']}
    
