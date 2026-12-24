"""Recordings from a Plaud device (Note, Note Pro, NotePin): transcript, summary and marks come into Ægis by themselves.

* ``client.py`` – sign-in and reading over Plaud's official, read-only connection (Plaud MCP, OAuth)
* ``store.py``  – connection, recordings and tasks in the encrypted database, private to each user
* ``abruf.py``  – fetching in the background, finding tasks, progress
* ``telegram.py`` – the command /aufnahmen
"""
from __future__ import annotations


class PlaudError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class SignInNeeded(PlaudError):
    """Plaud no longer accepts the stored sign-in; only the user can renew it."""

    def __init__(self, message: str = "Die Anmeldung bei Plaud ist abgelaufen. Bitte neu verbinden."):
        super().__init__(message, 409)


class Busy(PlaudError):
    """Plaud asks to slow down; ``wait`` seconds."""

    def __init__(self, wait: int = 60):
        super().__init__("Plaud bremst gerade die Abfragen. Ægis versucht es gleich noch einmal.", 429)
        self.wait = max(5, min(900, wait))
