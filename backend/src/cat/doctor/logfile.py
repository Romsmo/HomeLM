"""Cats eigenes Log als Datei (`data/cat.log`), damit die Fehlerhilfe es lesen kann.

Dasselbe wie in `docker logs homelm-backend`, aber auf zweimal 1 MB begrenzt und auch nach einem
Absturz noch da. Zugriffe auf Webseite und Dienste stehen nicht darin.
"""

import logging
import re
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path

log = logging.getLogger("cat")

MAX_BYTES = 1_000_000
_START = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ")
_BAD = re.compile(r"^\S+ \S+ (WARNING|ERROR|CRITICAL) ")
_LOUD = ("httpx", "httpcore", "cat.audit")  # jede Anfrage eine Zeile, steht schon im Protokoll


def _worth_keeping(record: logging.LogRecord) -> bool:
    return record.levelno >= logging.WARNING or not record.name.startswith(_LOUD)


def attach(path: Path) -> Callable[[], None]:
    """Schreibt ab jetzt mit. Gibt die Funktion zum Beenden zurück."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=1, encoding="utf-8")
    except OSError:
        log.warning("Log-Datei nicht beschreibbar: %s", path)
        return lambda: None
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    handler.addFilter(_worth_keeping)
    # uvicorn reicht seine Meldungen nicht nach oben weiter, darunter Fehler in Anfragen.
    loggers = [logging.getLogger(), logging.getLogger("uvicorn")]
    for logger in loggers:
        logger.addHandler(handler)

    def detach() -> None:
        for logger in loggers:
            logger.removeHandler(handler)
        handler.close()

    return detach


def entries(path: Path) -> list[str]:
    """Alle Einträge, älteste zuerst. Ein Traceback gehört zu seiner Meldung."""
    found: list[str] = []
    for part in (path.with_name(path.name + ".1"), path):
        try:
            text = part.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if _START.match(line) or not found:
                found.append(line)
            else:
                found[-1] += "\n" + line
    return found


def is_problem(entry: str) -> bool:
    return bool(_BAD.match(entry))
