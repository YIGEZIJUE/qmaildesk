"""Small pure helpers for window automation policy.

The main window owns QTimer objects and user-interface side effects; the
decision of *whether* a timer may act lives here so the rules can be unit
tested without constructing a window.
"""

from __future__ import annotations

from enum import Enum, auto


class AutoLockDecision(Enum):
    LOCK = auto()
    RESET_ACTIVITY = auto()
    SKIP = auto()


def decide_auto_lock(
    *,
    portable: bool,
    portable_locked: bool,
    vault_unlocked: bool,
    has_account: bool,
    has_dialog: bool,
    has_composers: bool,
    auto_lock_minutes: int,
    idle_seconds: float,
) -> AutoLockDecision:
    """Decide whether idle auto-lock should fire now."""
    if not portable or portable_locked or not has_account or not vault_unlocked:
        return AutoLockDecision.SKIP
    if has_dialog or has_composers:
        # Do not interrupt a dialog or an unsent composer; retry later.
        return AutoLockDecision.RESET_ACTIVITY
    minutes = max(0, int(auto_lock_minutes or 0))
    if minutes > 0 and idle_seconds >= minutes * 60:
        return AutoLockDecision.LOCK
    return AutoLockDecision.SKIP


def decide_auto_refresh(
    *,
    has_account: bool,
    has_folder: bool,
    portable_locked: bool,
    has_dialog: bool,
    page_loading: bool,
    message_op: bool,
) -> bool:
    """Whether the periodic poll may refresh the current view."""
    if not has_account or not has_folder or portable_locked or has_dialog:
        return False
    return not (page_loading or message_op)
