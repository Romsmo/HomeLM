"""Wer darf was: der Nutzer mit Passwort (nur https), Cat und openHAB mit je einem eigenen Token."""

import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path

from musicplayer.files import secret, write_atomic

COOKIE = "musik_session"
SESSION_S = 30 * 86400
MIN_PASSWORD = 10
TRIES = 5
LOCK_S = 60.0


class AccessError(RuntimeError):
    """Text für den Nutzer."""


def _digest(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


class Access:
    def __init__(self, data: Path) -> None:
        self._file = data / "password.json"
        self.cat_token = secret(data / "cat.token")
        self.openhab_token = secret(data / "openhab.token")
        self._key = secret(data / "session.key")
        self._row: dict[str, str] = {}
        if self._file.exists():  # unlesbar: Der Start scheitert, statt offen zu sein
            self._row = json.loads(self._file.read_text(encoding="utf-8"))
        self._failed = 0
        self._locked_until = 0.0
        # Steht nur im Log des Containers: Sonst könnte jeder, der die Seite zuerst findet, sie sich
        # aneignen.
        self.setup_code = secrets.token_hex(4)

    @property
    def ready(self) -> bool:
        return bool(self._row)

    def setup(self, password: str, code: str) -> None:
        """Beim allerersten Aufruf legt der Nutzer das Passwort fest. Danach nie wieder so."""
        if self.ready:
            raise AccessError("Es gibt schon ein Passwort.")
        self._try(same(code.strip().lower(), self.setup_code), "Der Einrichtungscode stimmt nicht.")
        if len(password) < MIN_PASSWORD:
            raise AccessError(f"Bitte mindestens {MIN_PASSWORD} Zeichen.")
        salt = secrets.token_hex(16)
        row = {"salt": salt, "hash": _digest(password, salt)}
        write_atomic(self._file, json.dumps(row))
        self._row = row

    def check(self, password: str) -> None:
        self._unlocked()
        right = self.ready and hmac.compare_digest(
            _digest(password, self._row["salt"]), self._row["hash"]
        )
        self._try(right, "Das Passwort stimmt nicht.")

    def _unlocked(self) -> None:
        if time.monotonic() < self._locked_until:
            raise AccessError("Zu viele Versuche. Bitte warte eine Minute.")

    def _try(self, right: bool, problem: str) -> None:
        self._unlocked()
        if right:
            self._failed = 0
            return
        self._failed += 1
        if self._failed >= TRIES:
            self._failed, self._locked_until = 0, time.monotonic() + LOCK_S
        raise AccessError(problem)

    def _sign(self, until: str) -> str:
        # Der Hash steckt mit drin: Ein neues Passwort beendet alle Sitzungen.
        key = f"{self._key}{self._row.get('hash', '')}".encode()
        return hmac.new(key, until.encode(), "sha256").hexdigest()

    def session(self) -> str:
        until = str(int(time.time()) + SESSION_S)
        return f"{until}.{self._sign(until)}"

    def signed_in(self, cookie: str) -> bool:
        until, _, sign = cookie.partition(".")
        if not self.ready or not until.isdigit() or int(until) < time.time():
            return False
        return hmac.compare_digest(sign.encode(), self._sign(until).encode())


def same(given: str, token: str) -> bool:
    return bool(token) and hmac.compare_digest(given.encode(), token.encode())
