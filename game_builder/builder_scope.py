"""Request-local authoring storage. Never redirects the live Network's DB."""
from contextvars import ContextVar
from contextlib import contextmanager
from pathlib import Path

_workspace = ContextVar('elite_private_builder_workspace', default=None)

def current():
    return _workspace.get()

@contextmanager
def use(root):
    token = _workspace.set(Path(root))
    try:
        yield
    finally:
        _workspace.reset(token)
