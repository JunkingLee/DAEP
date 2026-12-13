"""Compatibility facade; implementation moved to app.workflow.runtime.service.

New code should import the canonical Workflow package directly.
"""
from importlib import import_module as _import_module
_target = _import_module("app.workflow.runtime.service")

def __getattr__(name):
    return getattr(_target, name)

def __dir__():
    return sorted(set(globals()) | set(dir(_target)))
