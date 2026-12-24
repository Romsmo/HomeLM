"""Was das Modell vom Gespräch zu sehen bekommt: das laufende Gespräch, nicht der ganze Tag.

Menschen beziehen sich mit "das" fast nur auf das eben Gesagte, und nach einer langen Pause
beginnt ein neues Gespräch (docs/memory.md). Alte Nachrichten kosten auf dem Server außerdem
Wartezeit (ca. 26 ms je Token) und verleiten das kleine Modell zu falschen Bezügen.
"""

import time

from cat.intents.replies import done_line
from cat.intents.text import tokenize
from cat.ws.protocol import ChatMessage

CONVERSATION_GAP_S = 15 * 60.0  # nach so langer Pause beginnt ein neues Gespräch
EXCHANGE_S = 5 * 60.0
MAX_CHARS = 90

_BACK = frozenset(
    "vorhin gestern vorgestern letztens neulich damals frueher letzte letzten letztes".split()
)
_TALKED = frozenset(
    "gesagt gefragt gesprochen erzaehlt besprochen geredet erwaehnt gemeint unterhalten".split()
)


def refers_back(question: str) -> bool:
    """Geht es ausdrücklich um Früheres ("Was habe ich gestern über Lena gesagt?")?"""
    words = set(tokenize(question))
    return bool(words & _TALKED) or bool(words & _BACK and words & {"ich", "wir", "du"})


def current_conversation(history: list[ChatMessage]) -> list[ChatMessage]:
    """Der Verlauf ab der letzten langen Pause."""
    start = 0
    for i in range(len(history) - 1, 0, -1):
        if history[i].ts - history[i - 1].ts > CONVERSATION_GAP_S:
            start = i
            break
    return history[start:]


def _short(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= MAX_CHARS else flat[: MAX_CHARS - 1].rstrip() + "…"


def recent_exchanges(history: list[ChatMessage], limit: int = 2, now: float | None = None) -> str:
    """Die letzten Runden mit Werkzeug oder fester Antwort als eine Zeile Kontext.

    Als Nachrichten stehen sie bewusst nicht im Verlauf (das Modell ahmt "Okay, Licht ist aus"
    sonst nach). Ganz ohne sie weiß es aber nicht, worauf sich "das" bezieht."""
    now = time.time() if now is None else now
    rows: list[str] = []
    for i in range(len(history) - 1, 0, -1):
        reply, asked = history[i], history[i - 1]
        if len(rows) == limit or now - reply.ts > EXCHANGE_S:
            break
        if not (reply.role == "assistant" and asked.role == "user" and asked.tooled):
            continue
        if len(tokenize(asked.text)) < 2:
            continue  # "Ja.", "Roman": ohne die Frage davor sinnlos
        said = _short(done_line(reply.model_text or reply.text))
        rows.append(f"„{_short(asked.text)}“ -> {said}")
    if not rows:
        return ""
    return "Eben im Gespräch (schon erledigt): " + " | ".join(reversed(rows))
