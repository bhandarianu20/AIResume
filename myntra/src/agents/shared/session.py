from contextvars import ContextVar
from typing import Dict
from time import monotonic

# Context-local session key used by tools to isolate per-session state
SESSION_KEY: ContextVar[str | None] = ContextVar("myntra_session_key", default=None)

# Lightweight registry to track last activity per session for cleanup
_SESSION_LAST_TOUCH: Dict[str, float] = {}

def set_session_key(key: str):
    """Set the context var for the current session and touch liveness."""
    token = SESSION_KEY.set(key)
    touch_session(key)
    return token

def get_session_key() -> str | None:
    return SESSION_KEY.get()

def register_session(key: str) -> None:
    if not key:
        return
    _SESSION_LAST_TOUCH[key] = monotonic()

def touch_session(key: str | None) -> None:
    if not key:
        return
    _SESSION_LAST_TOUCH[key] = monotonic()

def unregister_session(key: str) -> None:
    if not key:
        return
    _SESSION_LAST_TOUCH.pop(key, None)

def get_stale_sessions(max_idle_seconds: int) -> list[str]:
    now = monotonic()
    return [k for k, t in list(_SESSION_LAST_TOUCH.items()) if (now - t) > max_idle_seconds]

__all__ = [
    "SESSION_KEY",
    "set_session_key",
    "get_session_key",
    "register_session",
    "touch_session",
    "unregister_session",
    "get_stale_sessions",
]
