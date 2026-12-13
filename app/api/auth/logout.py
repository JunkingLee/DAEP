from fastapi import Header


def register_logout_route(app, conn, actor, require_member_actor, now, event):
    @app.post("/api/v1/auth/logout")
    def logout(authorization: str = Header(None)):
        member = actor(authorization)
        require_member_actor(member)
        with conn() as connection:
            connection.execute(
                "UPDATE members SET token_status='REVOKED',token_revoked_at=? WHERE id=?",
                (now(), member["id"]),
            )
            event(
                connection,
                "member.logout",
                member["id"],
                None,
                {"member_id": member["id"]},
                tenant_override=member.get("tenant_id", "tenant-default"),
            )
        return {"logged_out": True}
