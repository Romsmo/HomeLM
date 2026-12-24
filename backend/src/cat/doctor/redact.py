"""Geheimnisse aus allem entfernen, was an Claude geht."""

import re
from collections.abc import Callable

from pydantic import SecretStr

from cat.config import Settings

_PATTERNS = (
    (re.compile(r"\b(Bearer|Basic)\s+[\w.~+/=-]{6,}", re.IGNORECASE), r"\1 ***"),
    (
        re.compile(
            r"((?:token|passwor[dt]|secret|api[_-]?key|authorization|cookie)[\"']?\s*[=:]\s*[\"']?)"
            r"[^\s\"',;&]+",
            re.IGNORECASE,
        ),
        r"\1***",
    ),
    (re.compile(r"(://[^/\s:@]+:)[^/\s@]+@"), r"\1***@"),
)


def known_secrets(settings: Settings) -> list[str]:
    values = [getattr(settings, name) for name in type(settings).model_fields]
    texts = [v.get_secret_value() for v in values if isinstance(v, SecretStr)]
    return sorted({t for t in texts if len(t) >= 4}, key=len, reverse=True)


def redactor(settings: Settings) -> Callable[[str], str]:
    secrets = known_secrets(settings)

    def clean(text: str) -> str:
        for secret in secrets:
            text = text.replace(secret, "***")
        for pattern, repl in _PATTERNS:
            text = pattern.sub(repl, text)
        return text

    return clean
