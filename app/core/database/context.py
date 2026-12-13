"""Request-scoped database security context variables."""

import contextvars

_tenant_ctx=contextvars.ContextVar('daep_tenant_id',default='')
_admin_ctx=contextvars.ContextVar('daep_platform_admin',default=False)
_auth_lookup_ctx=contextvars.ContextVar('daep_auth_lookup',default=False)
_service_ctx=contextvars.ContextVar('daep_internal_service',default=False)
_member_ctx=contextvars.ContextVar('daep_member_id',default='')
_lifecycle_action_ctx=contextvars.ContextVar('daep_lifecycle_action',default='')
_agent_ctx=contextvars.ContextVar('daep_agent_id',default='')
