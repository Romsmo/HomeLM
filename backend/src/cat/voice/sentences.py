"""Zerlegt einen Textstrom (LLM-Deltas) in sprechbare Sätze für eine frühe Sprachausgabe."""

import re

# Satzende: . ! ? oder Zeilenumbruch, danach Leerzeichen/Ende. Abkürzungen wie "z. B." und
# Dezimalzahlen ("21,5") sollen nicht trennen.
_ABBREVIATIONS = r"(?<!\bz\.)(?<!\bB\.)(?<!\bbzw\.)(?<!\bca\.)(?<!\bu\.)(?<!\bd\.)(?<!\bNr\.)"
_END = re.compile(_ABBREVIATIONS + r"(?<=[.!?])\s+|\n+")
MIN_SENTENCE = 12  # sehr kurze Stücke ("Ja.") werden mit dem nächsten Satz verbunden


# Beim ersten Satz einer entstehenden Antwort genügt ein Teilsatz: Den Rest spricht Cat nach.
_CLAUSE = re.compile(r"\s*\S.{28,}?[^\d\s],(?=\s)", re.DOTALL)
WHOLE = 40  # ein so langes Stück auf einmal ist eine fertige Antwort, kein Textstrom


def opening(text: str) -> str:
    """Der Anfang einer Antwort, der für sich gesprochen werden kann, sonst leer."""
    found = _CLAUSE.match(text)
    return found[0] if found else ""


class SentenceChunker:
    def __init__(self) -> None:
        self._buffer = ""
        self._begun = False

    def feed(self, text: str) -> list[str]:
        whole = not self._buffer and len(text) > WHOLE and text.rstrip()[-1:] in ".!?"
        self._buffer += text
        sentences: list[str] = []
        start = 0
        for match in _END.finditer(self._buffer):
            candidate = self._buffer[start : match.start()].strip()
            if not candidate:
                start = match.end()
                continue
            # Ende muss ein Satzzeichen sein oder ein Zeilenumbruch; kurze Stücke zusammenhalten.
            if len(candidate) < MIN_SENTENCE and not candidate.endswith(("!", "?")):
                continue
            sentences.append(candidate)
            start = match.end()
        self._buffer = self._buffer[start:]
        if not self._begun and not sentences and not whole and (part := opening(self._buffer)):
            sentences.append(part.strip())
            self._buffer = self._buffer[len(part) :]
        self._begun = self._begun or bool(sentences) or whole
        return sentences

    def flush(self) -> str | None:
        rest = self._buffer.strip()
        self._buffer = ""
        return rest or None
