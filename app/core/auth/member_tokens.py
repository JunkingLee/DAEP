"""Member API-token issuance and lifecycle helpers."""

import hashlib
import secrets


def build_member_token_issuer(*, conn, now):
    """Create a member-token issuer with application-owned persistence dependencies."""
    def issue_member_token(member_id, *, connection=None):
        raw=secrets.token_urlsafe(48)
        digest=hashlib.sha256(raw.encode()).hexdigest()
        created=now()
        def write(c):
            c.execute("UPDATE members SET token=?,token_status='ACTIVE',token_created_at=?,token_revoked_at=NULL WHERE id=?",(digest,created,member_id))
        if connection is not None:
            write(connection)
        else:
            with conn() as c:
                write(c)
        return raw

    return issue_member_token
