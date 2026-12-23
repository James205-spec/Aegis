"""Counts attempts at a password, so that nobody can try one after the other.

The attempt is written down **before** the password is checked, together with the count in one transaction. Checking first
and counting the failures afterwards would let many requests at the same moment all pass the check.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .db import now

if TYPE_CHECKING:
    from .core import Core

MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
MESSAGE = "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen."


def begin(core: "Core", key: str) -> bool:
    """Registers one attempt. False: too many already, do not even look at the password."""
    since = now() - LOCK_SECONDS
    with core.db.tx():
        core.db.x("DELETE FROM login_attempts WHERE ts < ?", (since,))
        if core.db.val("SELECT count(*) FROM login_attempts WHERE key = ? AND ts >= ?", (key, since)) >= MAX_ATTEMPTS:
            return False
        core.db.x("INSERT INTO login_attempts(key, ts) VALUES(?,?)", (key, now()))
    return True


def succeeded(core: "Core", key: str) -> None:
    core.db.x("DELETE FROM login_attempts WHERE key = ?", (key,))
