"""Provision a database-scoped PostgreSQL backup login."""
import os

import psycopg
from psycopg import sql

password = os.environ["DAEP_BACKUP_DB_PASSWORD"]
if not password:
    raise SystemExit("DAEP_BACKUP_DB_PASSWORD must not be empty")

with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
    database = connection.execute("SELECT current_database()").fetchone()[0]
    exists = connection.execute(
        "SELECT oid FROM pg_roles WHERE rolname = 'daep_backup'"
    ).fetchone()
    role = sql.Identifier("daep_backup")
    password_literal = sql.Literal(password)
    if exists:
        role_oid = exists[0]
        connection.execute(
            sql.SQL(
                "ALTER ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE INHERIT NOREPLICATION BYPASSRLS"
            ).format(role, password_literal)
        )
        # Remove inherited cluster-wide capabilities from legacy installations.
        memberships = connection.execute(
            """
            SELECT parent.rolname
            FROM pg_auth_members AS membership
            JOIN pg_roles AS parent ON parent.oid = membership.roleid
            WHERE membership.member = %s
            """,
            (role_oid,),
        ).fetchall()
        for (parent_role,) in memberships:
            connection.execute(
                sql.SQL("REVOKE {} FROM {}").format(
                    sql.Identifier(parent_role), role
                )
            )
    else:
        connection.execute(
            sql.SQL(
                "CREATE ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE INHERIT NOREPLICATION BYPASSRLS"
            ).format(role, password_literal)
        )

    # Keep read access inside the application database. Do not grant the
    # cluster-wide pg_read_all_data predefined role.
    connection.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(database), role
        )
    )
    connection.execute("GRANT USAGE ON SCHEMA public TO daep_backup")
    connection.execute(
        "GRANT SELECT ON ALL TABLES IN SCHEMA public TO daep_backup"
    )
    connection.execute(
        "GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO daep_backup"
    )
    # Production migrations create objects as daep_bootstrap before ownership
    # is transferred to daep_schema_owner. Cover future migration-created data.
    connection.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE daep_bootstrap IN SCHEMA public "
        "GRANT SELECT ON TABLES TO daep_backup"
    )
    connection.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE daep_bootstrap IN SCHEMA public "
        "GRANT SELECT ON SEQUENCES TO daep_backup"
    )
