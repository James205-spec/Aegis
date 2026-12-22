"""JSON ohne NaN/Unendlich.

Browser und ``json.dumps(..., allow_nan=False)`` (so rendert FastAPI) kennen kein ``NaN``. Ein einziger ungültiger
Verlustwert aus einem Training (z. B. „kein Prüfsatz“ oder ein Überlauf auf der Grafikkarte) machte vorher die ganze
Feintuning-Seite mit „500 Internal Server Error“ unbrauchbar – dauerhaft, weil der Wert gespeichert war. Hier wird
jeder nicht endliche Wert zu ``null``.
"""
from __future__ import annotations

import json
import math
from typing import Any

from fastapi.responses import JSONResponse

from . import servertext


def finite(value: Any) -> Any:
    """NaN/±Unendlich (auch verschachtelt) → None. Alles andere bleibt, wie es ist."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(v) for v in value]
    return value


def dumps(value: Any, **kwargs: Any) -> str:
    """Wie ``json.dumps``, aber nie mit NaN im Text (gültiges JSON für Browser und andere Geräte)."""
    kwargs.setdefault("ensure_ascii", False)
    return json.dumps(finite(value), allow_nan=False, **kwargs)


class SafeJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        # Texts the server wrote (labels, notes, hints) in the language of the request (nightly list L4c)
        content = servertext.translate_json(content)
        try:
            return json.dumps(content, ensure_ascii=False, allow_nan=False, indent=None,
                              separators=(",", ":")).encode("utf-8")
        except ValueError:  # NaN/Unendlich irgendwo drin – nur dann der (langsamere) Weg über finite()
            return json.dumps(finite(content), ensure_ascii=False, allow_nan=False, indent=None,
                              separators=(",", ":")).encode("utf-8")
