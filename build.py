"""Produce the single-file Telegram payload; fail on either Telegram size limit."""
import re
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def build():
    source = ROOT / "widget"
    html = (source / "template.html").read_text(encoding="utf-8")
    html = html.replace("/*STYLE*/", (source / "style.css").read_text(encoding="utf-8"))
    html = html.replace("/*SCRIPT*/", (source / "client.js").read_text(encoding="utf-8"))
    html = re.sub(r"\n\s*", "\n", html)
    raw = html.encode("utf-8")
    packed = zlib.compress(raw, 9)
    if len(raw) > 32768 or len(packed) > 4096:
        raise ValueError(f"Widget exceeds Telegram limits: {len(raw)} raw / {len(packed)} zlib bytes")
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist" / "widget.html").write_bytes(raw)
    return html, len(raw), len(packed)


if __name__ == "__main__":
    _, raw_size, packed_size = build()
    print(f"dist/widget.html: {raw_size}/32768 bytes; zlib: {packed_size}/4096 bytes")
