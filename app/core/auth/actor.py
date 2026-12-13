"""Member and Agent bearer-token resolution with tenant context binding."""

import hashlib
from fastapi import HTTPException


def build_actor_resolver(*, conn, now, auth_lookup_ctx, tenant_ctx,
                         member_ctx, admin_ctx, agent_ctx, is_admin,
                         authenticate_agent_token):
    """Build the shared API actor resolver from application-owned dependencies."""
    def actor(authorization):
        if not authorization or not authorization.startswith('Bearer '):
            raise HTTPException(401, 'Bearer token required')

        token = hashlib.sha256(authorization[7:].encode()).hexdigest()
        lookup_reset = auth_lookup_ctx.set(True)
        try:
            with conn() as c:
                member = c.execute(
                    "SELECT * FROM daep_authenticate_member(?,?)",
                    (token, now()),
                ).fetchone()
        finally:
            auth_lookup_ctx.reset(lookup_reset)

        if not member:
            try:
                ident = authenticate_agent_token(conn, authorization[7:])
                data = {
                    'id': ident['owner_member_id'],
                    'tenant_id': ident['tenant_id'],
                    'role': 'developer',
                    'actor_type': 'AGENT',
                    'agent_id': ident['agent_id'],
                    'agent_status': ident['agent_status'],
                }
                tenant_ctx.set(data['tenant_id'])
                member_ctx.set(data['id'])
                admin_ctx.set(False)
                agent_ctx.set(data['agent_id'])
                return data
            except HTTPException:
                raise HTTPException(401, 'Invalid token')

        data = dict(member)
        data['actor_type'] = 'MEMBER'
        tenant_ctx.set(data.get('tenant_id', ''))
        member_ctx.set(data.get('id', ''))
        admin_ctx.set(is_admin(data))
        agent_ctx.set('')
        return data

    return actor
