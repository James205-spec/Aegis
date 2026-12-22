"""Denkprozesse von Sprachmodellen aus der Antwort herausfiltern.

Reasoning-Modelle schreiben ihr Nachdenken je nach Modell, Ollama-Version und Vorlage in den Antworttext:
``<think>…</think>`` (Qwen 3, DeepSeek R1), ``<thinking>``, ``[THINK]…[/THINK]`` (Magistral), die Kanäle von gpt-oss
(``<|channel|>analysis<|message|>…``) oder wie die Ollama-Kommandozeile „Thinking… …done thinking.“. Manchmal fehlt
der öffnende Teil (er steckt in der Vorlage), dann steht nur ``</think>`` hinter dem Nachdenken – oder das Nachdenken
endet unvollständig am Schluss. Im Chat soll davon nichts zu sehen sein.

- ``strip(text)``: die fertige Antwort ohne Nachdenken.
- ``StreamFilter``: dasselbe beim Mitschreiben. ``feed`` liefert den neu sichtbaren Text; stellt sich erst später
  heraus, dass schon Gezeigtes Nachdenken war (nur ``</think>`` ohne Anfang), meldet ``reset`` den neuen Stand. Text,
  der wie Nachdenken beginnt („Okay, the user …“), hält er zurück, bis klar ist, was er ist – die fertige Antwort
  kommt ohnehin vollständig.
"""
from __future__ import annotations

import re

_TAGS = r"think|thinking|thought|thoughts|reasoning|reflection|scratchpad"
_PAIRED = [
    re.compile(rf"<(?P<t>{_TAGS})\b[^>]*>.*?</(?P=t)\s*>", re.S | re.I),
    re.compile(r"\[THINK\].*?\[/THINK\]", re.S | re.I),
    re.compile(r"<\|channel\|>\s*(?:analysis|commentary)\s*<\|message\|>.*?(?=<\|end\|>|<\|start\|>|<\|channel\|>|$)",
               re.S | re.I),
    re.compile(r"(?:^|\n)\s*Thinking\.\.\.\s*\n.*?\.\.\.done thinking\.?", re.S | re.I),
]
_CLOSE = re.compile(rf"</(?:{_TAGS})\s*>|\[/THINK\]|\.\.\.done thinking\.?", re.I)
_OPEN = re.compile(rf"<(?:{_TAGS})\b[^>]*>|\[THINK\]|(?:^|\n)\s*Thinking\.\.\.\s*(?:\n|$)", re.I)
_HARMONY_FINAL = re.compile(r"<\|channel\|>\s*final\s*<\|message\|>", re.I)
_HARMONY_TOKEN = re.compile(r"<\|[a-z_]+\|>", re.I)
_HARMONY_PLAIN = re.compile(r"^\s*analysis.*?assistant\s*final", re.S | re.I)  # Steuerzeichen schon entfernt
_TRAILING = re.compile(r"(?:^|\n)[ \t]*(?:\.\.\.)?[ \t]*(?:done[ \t]+)?thinking[ \t]*(?:\.\.\.|…|\.)?[ \t]*$", re.I)
# Anfang eines Markers, der noch nicht vollständig angekommen ist („<thi“, „[TH“, „<|chan“)
_PARTIAL = re.compile(r"(?:<[/|]?[a-z_|]{0,12}|\[/?[a-z]{0,5}|(?:^|\n)[ \t]*(?:\.{1,3}(?:d[a-z ]{0,12})?|"
                      r"t(?:h(?:i(?:n(?:k(?:i(?:n(?:g)?)?)?)?)?)?)?\.{0,3}))$", re.I)
# So beginnen ausgeschriebene Denkprozesse (Englisch denken die meisten Modelle, auch bei deutscher Frage)
_REASONING = re.compile(r"^\s*(?:okay|alright|hmm|so,|well,|first,|let me|let's|i need to|i should|i will|the user|"
                        r"der nutzer|die nutzerin|ich sollte|ich muss)\b|\b(?:the user (?:is|wants|asks|said|"
                        r"says)|der nutzer (?:fragt|möchte|will|sagt))\b", re.I)
_MARKERS = ("<", "[", "hinking", "analysis")


def strip(text: str, partial: bool = False) -> str:
    """Antwort ohne Nachdenken. ``partial``: Text wird noch geschrieben – unvollständige Marker und ein offener
    Denkblock am Ende bleiben verborgen."""
    if not text or (not any(m in text for m in _MARKERS) and not (partial and _REASONING.search(text[:400]))):
        return text or ""
    out = text
    final = _HARMONY_FINAL.search(out)
    if final:  # gpt-oss: nur der Kanal „final“ ist die Antwort
        out = out[final.end():]
    for pattern in _PAIRED:
        out = pattern.sub("", out)
    close = None
    for close in _CLOSE.finditer(out):
        pass
    if close and (partial or out[close.end():].strip()):  # Abschluss ohne Anfang: alles davor war Nachdenken
        out = out[close.end():]
    elif close:  # Marker ganz am Schluss: war alles davor Nachdenken – oder hängt er nur an der Antwort?
        out = "" if _REASONING.search(out[:close.start()][:600]) else out[:close.start()]
    opened = _OPEN.search(out)
    if opened:  # Anfang ohne Abschluss: Nachdenken bis zum Ende (abgebrochen oder noch im Gang)
        out = out[:opened.start()]
    out = _HARMONY_TOKEN.sub("", out)
    out = _HARMONY_PLAIN.sub("", out)
    if partial and not close and _REASONING.search(out[:400]):
        return ""  # sieht nach ausgeschriebenem Nachdenken aus: erst zeigen, wenn klar ist, dass es Antwort ist
    if partial:
        tail = _PARTIAL.search(out)
        if tail and tail.group(0):
            out = out[:tail.start()]
        return out.lstrip()
    out = _TRAILING.sub("", out)
    return out.strip()


class StreamFilter:
    """Filtert beim Mitschreiben. ``feed(stück)`` → neu sichtbarer Text; ``reset`` ist danach None oder der
    vollständige sichtbare Text, wenn bereits Gezeigtes zurückgenommen werden muss."""

    def __init__(self) -> None:
        self.raw = ""
        self.shown = ""
        self.reset: str | None = None

    def feed(self, chunk: str) -> str:
        self.reset = None
        self.raw += chunk or ""
        visible = strip(self.raw, partial=True)
        if visible.startswith(self.shown):
            new = visible[len(self.shown):]
            self.shown = visible
            return new
        self.shown = visible
        self.reset = visible
        return ""

    def finish(self) -> str:
        """Ende der Antwort: zurückgehaltene Reste (unvollständig wirkende Marker, ein „Okay, …“-Anfang) freigeben.
        Liefert den restlichen Text; ``reset`` wie bei ``feed``."""
        self.reset = None
        visible = strip(self.raw)
        if visible.startswith(self.shown):
            new = visible[len(self.shown):]
        else:
            new, self.reset = "", visible
        self.shown = visible
        return new
