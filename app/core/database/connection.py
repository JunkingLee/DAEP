"""PostgreSQL connection and legacy SQL compatibility adapter."""

import os

from app.core.database.context import (
    _tenant_ctx, _admin_ctx, _auth_lookup_ctx, _service_ctx,
    _member_ctx, _lifecycle_action_ctx,
)

DATABASE_URL = os.getenv('DATABASE_URL', '')
PRIVILEGED_DATABASE_URL = os.getenv('DAEP_PRIVILEGED_DATABASE_URL', '')

class _PGRow(dict):
    """Mapping row with legacy positional access for existing test assertions."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)
    def __eq__(self, other):
        if isinstance(other, tuple):
            return tuple(self.values()) == other
        return super().__eq__(other)
    def __iter__(self):
        return iter(self.values())

class _PGNoopCursor:
    rowcount = 0
    def fetchone(self): return None
    def fetchall(self): return []

class _PGCursor:
    def __init__(self, cur): self.cur=cur
    @property
    def rowcount(self): return self.cur.rowcount
    def fetchone(self):
        r=self.cur.fetchone()
        return None if r is None else _PGRow(r)
    def fetchall(self):
        return [_PGRow(r) for r in self.cur.fetchall()]
    def __iter__(self):
        return iter(self.fetchall())

class _PGConn:
    def __init__(self,url):
        import psycopg
        from psycopg.rows import dict_row
        self.c=psycopg.connect(url,row_factory=dict_row)
        self.c.execute("SELECT set_config('app.tenant_id', %s, false), set_config('app.member_id', %s, false), set_config('app.lifecycle_action', %s, false), set_config('app.platform_admin', %s, false), set_config('app.internal_service', %s, false), set_config('app.auth_lookup', %s, false)",(
            _tenant_ctx.get() or '', _member_ctx.get() or '', _lifecycle_action_ctx.get() or '',
            'true' if _admin_ctx.get() else 'false', 'true' if _service_ctx.get() else 'false',
            'true' if _auth_lookup_ctx.get() else 'false'))
    def __enter__(self): return self
    def __exit__(self,typ,val,tb):
        if typ: self.c.rollback()
        else: self.c.commit()
        self.c.close()
    def execute(self,sql,args=()):
        if sql.strip().upper() == 'PRAGMA FOREIGN_KEYS=ON':
            return _PGCursor(_PGNoopCursor())
        if stripped := sql.strip().upper():
            if stripped == "SELECT NAME FROM SQLITE_MASTER WHERE TYPE='TABLE'":
                sql="SELECT tablename AS name FROM pg_tables WHERE schemaname='public'"
                return _PGCursor(self.c.execute(sql))
        if sql.strip().upper() == 'BEGIN IMMEDIATE':
            sql='BEGIN'
        stripped=sql.strip()
        if stripped.upper().startswith('PRAGMA TABLE_INFO('):
            table=stripped[len('PRAGMA TABLE_INFO('):].split(')',1)[0].strip().strip("'\\\"")
            sql="SELECT ordinal_position - 1 AS cid, column_name AS name, data_type AS type, " \
                "CASE WHEN is_nullable='NO' THEN 1 ELSE 0 END AS notnull, column_default AS dflt_value, 0 AS pk " \
                "FROM information_schema.columns WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position"
            args=(table,)
        elif stripped.upper().startswith('PRAGMA INDEX_LIST('):
            table=stripped[len('PRAGMA INDEX_LIST('):].split(')',1)[0].strip().strip("'\\\"")
            sql="SELECT 0 AS seq, indexname AS name, CASE WHEN indisunique THEN 1 ELSE 0 END AS unique_flag, CASE WHEN indisunique THEN 1 ELSE 0 END AS unique, 'c' AS origin, 0 AS partial " \
                "FROM pg_indexes i JOIN pg_class c ON c.relname=i.indexname JOIN pg_index x ON x.indexrelid=c.oid " \
                "WHERE i.schemaname='public' AND i.tablename=%s ORDER BY i.indexname"
            args=(table,)
        elif stripped.upper().startswith('PRAGMA INDEX_INFO('):
            index=stripped[len('PRAGMA INDEX_INFO('):].split(')',1)[0].strip().strip("'\\\"")
            sql="SELECT 0 AS seqno, 0 AS cid, a.attname AS name FROM pg_index ix " \
                "JOIN pg_class c ON c.oid=ix.indexrelid JOIN pg_attribute a ON a.attrelid=ix.indrelid " \
                "AND a.attnum=ANY(ix.indkey) WHERE c.relname=%s ORDER BY a.attnum"
            args=(index,)
        else:
            insert_ignore = stripped.upper().startswith('INSERT OR IGNORE')
            sql=sql.replace('%','%%').replace('?','%s').replace('INSERT OR IGNORE','INSERT')
            if insert_ignore and 'ON CONFLICT' not in sql.upper():
                sql += ' ON CONFLICT DO NOTHING'
        return _PGCursor(self.c.execute(sql,args))
    def commit(self): self.c.commit()
    def rollback(self): self.c.rollback()
    def close(self): self.c.close()

def conn():
    if not DATABASE_URL.startswith(('postgresql://','postgres://')):
        raise RuntimeError('PostgreSQL is required: set DATABASE_URL to a PostgreSQL connection URL')
    privileged = _admin_ctx.get() or _service_ctx.get()
    if privileged:
        if not PRIVILEGED_DATABASE_URL:
            raise RuntimeError('DAEP_PRIVILEGED_DATABASE_URL is required for platform-admin and internal-service PostgreSQL operations')
        return _PGConn(PRIVILEGED_DATABASE_URL)
    return _PGConn(DATABASE_URL)

def begin_serialized_write(c):
    """PostgreSQL transaction semantics are required for serialized writes."""
    return None
