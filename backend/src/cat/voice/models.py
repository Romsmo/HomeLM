"""Modelle von sherpa-onnx einmalig herunterladen, mit Kontrolle der Prüfsumme."""

import hashlib
import logging
import shutil
import tarfile
import urllib.request
from pathlib import Path

log = logging.getLogger("cat.voice")


def fetch_model(target: Path, url: str, sha256: str) -> Path:
    """Das Archiv unter `url` nach `target` entpacken, falls es dort noch nicht liegt. Der Ordner
    im Archiv muss wie `target` heißen."""
    if target.is_dir():
        return target
    root = target.parent
    root.mkdir(parents=True, exist_ok=True)
    log.info("Lade das Modell %s einmalig herunter", target.name)
    archive, unpacked = root / "model.part", root / "unpacked.part"
    try:
        digest = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=60) as resp, archive.open("wb") as out:
            while block := resp.read(1 << 20):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != sha256:
            raise ValueError("Prüfsumme des Modells stimmt nicht")
        shutil.rmtree(unpacked, ignore_errors=True)
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(unpacked, filter="data")
        (unpacked / target.name).rename(target)  # erst jetzt gilt das Modell als vorhanden
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(unpacked, ignore_errors=True)
    return target
