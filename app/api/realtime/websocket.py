import asyncio, hashlib
from fastapi import WebSocket, WebSocketDisconnect

def register_notification_websocket_route(app, conn, DATABASE_URL, now, auth_lookup_ctx, tenant_ctx, admin_ctx):
    @app.websocket('/ws/v1')
    async def websocket_endpoint(ws:WebSocket,token:str='',after:int=0):
        # Best-effort online notification channel. The durable inbox remains the source of truth.
        lookup_reset=_auth_lookup_ctx.set(True)
        try:
            with conn() as c: member=(c.execute("SELECT id,tenant_id,role FROM daep_authenticate_member(?,?)",(hashlib.sha256(token.encode()).hexdigest(),now())).fetchone() if DATABASE_URL.startswith(('postgresql://','postgres://')) else c.execute("SELECT id,tenant_id,role FROM members WHERE token=? AND token_status='ACTIVE' AND password_status='ACTIVE' AND (token_expires_at IS NULL OR token_expires_at>?)",(hashlib.sha256(token.encode()).hexdigest(),now())).fetchone())
        finally:
            _auth_lookup_ctx.reset(lookup_reset)
        if not member: await ws.close(code=1008); return
        cursor=max(0,after)
        _tenant_ctx.set(member['tenant_id']); _admin_ctx.set(member['role']=='admin' and member['tenant_id']=='tenant-default')
        await ws.accept()
        try:
            await ws.send_json({'type':'connected','at':now(),'cursor':cursor,'delivery':'best-effort; reconnect with after=<last processed seq> or recover via inbox'})
            while True:
                with conn() as c:
                    rows=[dict(r) for r in c.execute("SELECT * FROM messages WHERE recipient_member_id=? AND status='PENDING' AND seq>? ORDER BY seq LIMIT 100",(member['id'],cursor))]
                    if rows:
                        for r in rows:
                            await ws.send_json({'type':'notification','message':r})
                            cursor=max(cursor,r['seq'])
                            c.execute('UPDATE messages SET attempts=attempts+1,last_attempt_at=? WHERE id=?',(now(),r['id']))
                try: await asyncio.wait_for(ws.receive_text(),timeout=3.0)
                except asyncio.TimeoutError: pass
        except WebSocketDisconnect: pass
