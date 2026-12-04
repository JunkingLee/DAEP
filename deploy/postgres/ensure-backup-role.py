"""Idempotently provision the isolated PostgreSQL backup login."""
import os

import psycopg
from psycopg import sql

password = os.environ["DAEP_BACKUP_DB_PASSWORD"]
if not password:
    raise SystemExit("DAEP_BACKUP_DB_PASSWORD must not be empty")

with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
    database = connection.execute("SELECT current_database()").fetchone()[0]
    exists = connection.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = 'daep_backup'"
    ).fetchone()
    role = sql.Identifier("daep_backup")
    password_literal = sql.Literal(password)
    if exists:
        connection.execute(
            sql.SQL(
                "ALTER ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE NOINHERIT NOREPLICATION BYPASSRLS"
            ).format(role, password_literal)
        )
    else:
        connection.execute(
            sql.SQL(
                "CREATE ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE NOINHERIT NOREPLICATION BYPASSRLS"
            ).format(role, password_literal)
        )
    connection.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(database), role
        )
    )
    connection.execute("GRANT pg_read_all_data TO daep_backup")
