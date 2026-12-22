"""Erzeugt das Windows-Symbol (aegis.ico) aus dem Mac-App-Symbol."""
import sys
from pathlib import Path

from PIL import Image

root = Path(__file__).resolve().parents[2]
target = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "dist" / "windows" / "aegis.ico"
target.parent.mkdir(parents=True, exist_ok=True)
Image.open(root / "desktop" / "macos" / "Resources" / "AppIcon-1024.png").convert("RGBA").save(
    target, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(target)
