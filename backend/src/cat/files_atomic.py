"""Kleine Konfigurationsdateien sicher schreiben: erst daneben, dann ersetzen."""

import os
from pathlib import Path


def write_atomic(path: Path, text: str) -> None:
    """Nach einem Absturz liegt entweder der alte oder der neue Stand da, nie ein halber."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
