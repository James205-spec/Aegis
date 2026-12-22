"""Bild- und Videoformate: HEIC/HEIF/AVIF (iPhone, Mac) lesbar machen und für Vorschau/OCR umwandeln."""
from __future__ import annotations

import io
from pathlib import Path

# Formate, die Browser, OCR und Sprachmodelle oft nicht direkt lesen – sie werden vor dem Lesen umgewandelt.
CONVERT_EXT = {".heic", ".heif", ".hif", ".avif", ".gif", ".jfif", ".jpe"}
_registered = False


class MediaError(ValueError):
    pass


def register_heif() -> bool:
    """Bindet pillow-heif ein, damit Pillow HEIC/HEIF/AVIF öffnet. Fehlt das Paket, bleibt es bei den übrigen Formaten."""
    global _registered
    if _registered:
        return True
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
        try:
            from pillow_heif import register_avif_opener

            register_avif_opener()
        except ImportError:  # neuere Versionen lesen AVIF schon über den HEIF-Öffner bzw. Pillow selbst
            pass
    except ImportError:
        return False
    _registered = True
    return True


def open_image(data: bytes):
    from PIL import Image

    register_heif()
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 – kaputte oder unbekannte Bilder sind kein Programmfehler
        raise MediaError("Das Bild lässt sich nicht lesen.") from exc
    return image


def normalize_image(filename: str, data: bytes) -> tuple[str, bytes]:
    """HEIC & Co. → JPEG (bzw. PNG bei Transparenz). Andere Dateien bleiben unverändert."""
    if Path(filename).suffix.lower() not in CONVERT_EXT:
        return filename, data
    from PIL import ImageOps

    image = open_image(data)
    image = ImageOps.exif_transpose(image) or image
    output = io.BytesIO()
    stem = Path(filename).stem or "bild"
    if image.mode in ("RGBA", "LA", "P") and "transparency" in image.info or image.mode in ("RGBA", "LA"):
        image.convert("RGBA").save(output, "PNG")
        return f"{stem}.png", output.getvalue()
    image.convert("RGB").save(output, "JPEG", quality=92)
    return f"{stem}.jpg", output.getvalue()
