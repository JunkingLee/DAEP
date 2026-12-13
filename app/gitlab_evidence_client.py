"""Compatibility facade; implementation moved to app.integrations.gitlab.client."""
from importlib import import_module as _import_module
_target = _import_module("app.integrations.gitlab.client")

def __getattr__(name):
    return getattr(_target, name)

def __dir__():
    return sorted(set(globals()) | set(dir(_target)))
