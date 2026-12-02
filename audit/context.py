from contextlib import contextmanager
from contextvars import ContextVar

current = ContextVar("audit", default={"user": None, "reason": ""})

@contextmanager
def audit_ctx(user, reason=""):
    tok = current.set({"user": user, "reason": reason})
    try: yield
    finally: current.reset(tok)
