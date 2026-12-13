"""Compatibility facade; implementation moved to app.api.integrations.gitlab_evidence."""
from importlib import import_module as _import_module
_target = _import_module("app.api.integrations.gitlab_evidence")

def __getattr__(name):
    return getattr(_target, name)

def __dir__():
    return sorted(set(globals()) | set(dir(_target)))
