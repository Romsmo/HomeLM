"""Zerlegt einen Textstrom (LLM-Deltas) in sprechbare Sätze für eine frühe Sprachausgabe."""

import re

from cat.voice.spoken import ends_sentence

# Satzende: . ! ? oder Zeilenumbruch, danach Leerzeichen. Ob ein Punkt wirklich eins ist ("am 2.
# Oktober", "z. B."), entscheidet `ends_sentence`.
_END = re.compile(r"(?<=[.!?])\s+|\n+")
MIN_SENTENCE = 12  # sehr kurze Stücke ("Ja.") werden mit dem nächsten Satz verbunden


# "am Freitag, dem 2. Oktober" bleibt dabei zusammen.
# Beim ersten Satz einer entstehenden Antwort genügt ein Teilsatz: Den Rest spricht Cat nach.
_CLAUSE = re.compile(r"\s*\S.{20,}?[^\d\s](?<!tag)(?<!woch),(?=\s)", re.DOTALL)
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
            if "\n" not in match[0]:
                ends = ends_sentence(candidate, self._buffer[match.end() :])
                if ends is None:
                    break  # Das nächste Wort entscheidet, es kommt gleich.
                if ends is False:
                    continue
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
