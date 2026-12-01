# PostgreSQL security roles (RC11)

DAEP uses PostgreSQL Row-Level Security (RLS). RC11 removes trust in caller-settable custom GUC flags for platform-admin and internal-service bypass. The bypass now requires the PostgreSQL login identity (session_user) to be a member of daep_privileged.

## Required connection separation

- DATABASE_URL: ordinary application connection. Its login must not be a member of daep_privileged, must not be a superuser, and must not have BYPASSRLS.
- DAEP_PRIVILEGED_DATABASE_URL: dedicated connection used only for bootstrap, platform-admin and internal-service operations. Its login must be a member of daep_privileged.
- Never point either URL at a PostgreSQL superuser in production.

The Alembic RC11 migration creates the daep_privileged NOLOGIN role. A DBA must create and grant a dedicated login. Example (replace passwords and role names to match the deployment):

```sql
CREATE ROLE daep_runtime LOGIN PASSWORD 'replace-runtime-password' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE daep_privileged_login LOGIN PASSWORD 'replace-privileged-password' NOSUPERUSER NOBYPASSRLS;
GRANT daep_privileged TO daep_privileged_login;
GRANT CONNECT ON DATABASE daep TO daep_runtime, daep_privileged_login;
GRANT USAGE ON SCHEMA public TO daep_runtime, daep_privileged_login;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO daep_runtime, daep_privileged_login;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO daep_runtime, daep_privileged_login;
```

Configure DATABASE_URL with daep_runtime and DAEP_PRIVILEGED_DATABASE_URL with daep_privileged_login. Restrict the privileged URL as a secret and rotate it independently.

## Important boundary

The tenant ID GUC remains application-supplied context. RLS is defense-in-depth against omitted tenant predicates; a party holding the ordinary database credential can set arbitrary custom GUC values and therefore impersonate a tenant. Do not expose database credentials to end users or agents. Use a least-privilege runtime role, parameterized SQL, and protect the API process. A future hardening step should bind tenant context to a signed database assertion or per-tenant database identity if the threat model includes a compromised application database credential.

## Verification

CI runs tests/postgres_rls_smoke.sql under a restricted session identity. It asserts that setting app.platform_admin=true or app.internal_service=true does not expose another tenant's rows.

## Authentication lookup (RC12)

The caller-settable app.auth_lookup flag is no longer an authorization mechanism.
RC12 removes the members auth-lookup RLS policy and replaces direct PostgreSQL
member-token SELECTs with public.daep_authenticate_member(token_hash, now).
That function is SECURITY DEFINER, owned by a dedicated NOLOGIN BYPASSRLS role,
and returns only the row matching the supplied SHA-256 token hash when the
token is active and unexpired. The application stores only token hashes.

The BYPASSRLS role is not a login and should not be granted to application
logins. EXECUTE on the narrow function is granted so the runtime can validate
a bearer token without broad SELECT access to the members table. The raw
database credential remains trusted infrastructure: protect it and do not
expose it to Agents or end users.

## RC53–RC56: database ownership and global-table RLS

The later hardening migrations add explicit ownership and least-privilege
boundaries. These controls are applied in addition to the tenant RLS policies
described above.

### Database object ownership

- `daep_schema_owner` is a dedicated `NOLOGIN`, `NOINHERIT`,
  `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`,
  `NOREPLICATION`, `NOBYPASSRLS` role.
- The `public` schema, application tables, partitioned tables and sequences
  are owned by `daep_schema_owner`, not by an application login.
- `daep_runtime` and `daep_privileged_login` receive only the schema usage
  and object privileges needed at runtime. They must not have `CREATE` on
  the application schema.
- The deployment finalization step and migration keep object ownership
  consistent. A production deployment must use the dedicated runtime and
  privileged connection URLs; do not use a superuser as either application
  identity.

### Dedicated SECURITY DEFINER identities

- Authentication lookup functions are owned by `daep_authenticator`, a
  restricted non-login identity with only the lookup privileges required by
  the function.
- Project lifecycle guard functions are owned by `daep_lifecycle_guard`.
  Its elevated row visibility is deliberately limited to reading
  `project_members`; it is not a general application identity.
- These functions use a fixed `search_path`, explicit execution grants,
  and restricted function ACLs. Do not grant application logins membership
  in either owner role.

### Global tables are not tenant-owned tables

The following tables are intentionally global because their records are
created or resolved before a tenant-scoped actor context exists, or because
they represent deployment-wide metadata. They still have RLS enabled and
forced; their policies are role-scoped rather than based on
`app.tenant_id`.

| Table | Runtime access | Privileged service access | Reason |
| --- | --- | --- | --- |
| `oidc_states` | Read/write through the application runtime role | Read/write | OIDC state is created before login and tenant resolution. |
| `schema_meta` | No access | Read/write | Internal bootstrap and schema metadata. |
| `schema_migrations` | No access | Read/write | Global migration ledger; retained for compatibility with legacy installations. |
| `tenants` | Read ACTIVE tenant rows only | Read all rows and write | Tenant directory lookup is needed before tenant context is established; lifecycle administration is privileged. |

The policies are explicit:

- `oidc_states` uses `daep_oidc_states_runtime` for
  `daep_runtime` and `daep_privileged_login`.
- `schema_meta` and `schema_migrations` are restricted to
  `daep_privileged_login`.
- `tenants` permits runtime SELECT only when `status = 'ACTIVE'`.
  The privileged service role can read all tenant rows and is the only role
  allowed to INSERT, UPDATE or DELETE tenant directory records.
- These global-table policies do not grant access to any tenant-owned
  business data and must not be used as templates for ordinary project,
  task, artifact or collaboration tables.

Do not disable RLS or remove FORCE RLS from these tables to make bootstrap
or login flows work. If a new pre-authentication or deployment-wide table is
introduced, document why it is global, grant the narrowest role set, add a
policy audit to `tests/postgres_rls_smoke.sql`, and add a migration regression
test.

### RLS smoke audit coverage

The PostgreSQL smoke audit checks:

- ENABLE and FORCE RLS for tenant-owned tables and the listed global tables.
- Exact role scope and predicates for the global-table policies.
- No runtime write policy on the global tenant directory.
- Restricted SECURITY DEFINER function owners, search paths and execution ACLs.
- Dedicated schema-owner and lifecycle-guard role attributes and privileges.

A successful smoke run is evidence for the tested database role and schema
configuration; it does not make a superuser connection safe for application
traffic, nor does it protect against compromise of the trusted application
database credential. Keep database credentials secret and use the documented
connection-role separation.
