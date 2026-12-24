"""Kleine Dateien im Datenordner: sicher schreiben, Geheimnisse beim ersten Start anlegen."""

import os
import secrets
from pathlib import Path


def write_atomic(path: Path, text: str, mode: int = 0o600) -> None:
    """Nach einem Absturz liegt entweder der alte oder der neue Stand da, nie ein halber."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as file:
        file.write(text)
    os.replace(tmp, path)


def secret(path: Path) -> str:
    """Zufälliges Token, das einen Neustart übersteht."""
    if not path.exists():
        write_atomic(path, secrets.token_urlsafe(32))
    return path.read_text(encoding="utf-8").strip()
