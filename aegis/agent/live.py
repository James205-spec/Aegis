"""Laufende Chat-Antworten zum Wiederanschließen.

Eine Antwort läuft auf dem Server als eigene Aufgabe – unabhängig davon, ob der Browser zusieht. Verlässt man den
Chat (anderer Bereich, Fenster zu, Handy gesperrt) und kommt zurück, schließt sich die Oberfläche wieder an: Sie
bekommt alles, was bisher passiert ist (Schritte, Text), und danach live den Rest. Mehrere Fenster können gleichzeitig
zusehen.

Gehalten wird nur im Arbeitsspeicher und nur, solange die Antwort läuft. Die fertige Antwort steht wie immer in der
(verschlüsselten) Datenbank.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any


class LiveRun:
    """Ereignisse einer laufenden Antwort: Verlauf zum Nachholen plus alle, die gerade zusehen."""

    def __init__(self, conversation_id: str, user_id: int) -> None:
        self.conversation_id = conversation_id
        self.user_id = user_id
        self.started = time.time()
        self.events: list[dict[str, Any]] = []
        self.watchers: set[asyncio.Queue] = set()
        self.finished = False

    def publish(self, event: dict[str, Any]) -> None:
        # Textstücke zusammenfassen: Beim Nachholen kommt der bisherige Text in einem Stück
        last = self.events[-1] if self.events else None
        if event.get("type") == "delta" and last is not None and last.get("type") == "delta":
            last["text"] = (last.get("text") or "") + (event.get("text") or "")
        else:
            self.events.append(dict(event))
        for queue in list(self.watchers):
            queue.put_nowait(event)

    def watch(self) -> asyncio.Queue:
        """Neuer Zuschauer: bekommt zuerst den Verlauf, danach jedes neue Ereignis, am Ende ``None``."""
        queue: asyncio.Queue = asyncio.Queue()
        for event in self.events:
            queue.put_nowait(dict(event))
        if self.finished:
            queue.put_nowait(None)
        else:
            self.watchers.add(queue)
        return queue

    def unwatch(self, queue: asyncio.Queue) -> None:
        self.watchers.discard(queue)

    def finish(self) -> None:
        self.finished = True
        for queue in list(self.watchers):
            queue.put_nowait(None)
        self.watchers.clear()


def start(registry: dict[str, LiveRun], conversation_id: str, user_id: int) -> LiveRun:
    run = LiveRun(conversation_id, user_id)
    registry[conversation_id] = run
    return run


def end(registry: dict[str, LiveRun], run: LiveRun) -> None:
    run.finish()
    if registry.get(run.conversation_id) is run:
        registry.pop(run.conversation_id, None)
