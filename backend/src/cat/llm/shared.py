"""Nebenaufgaben des lokalen Modells mit demselben Anfang wie die Gespräche.

Ollama behält nur den Anfang der letzten Anfrage. Jede Schreibaufgabe mit eigenem Systemprompt
verdrängt deshalb Cats Anweisungen, und die nächste Frage muss sie neu lesen (auf dem Server 10 bis
17 Sekunden, docs/reflex.md). Hier stehen die Anweisungen der Aufgabe in der Nutzernachricht, und
der Anfang bleibt gleich.
"""

from collections.abc import AsyncIterator, Callable

from cat.llm.base import LLMEvent, LLMProvider, Message, ToolSchema

Prefix = Callable[[], tuple[str, list[ToolSchema]]]


class SharedPrefix:
    def __init__(self, provider: LLMProvider, prefix: Prefix) -> None:
        self._provider = provider
        self._prefix = prefix

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSchema]
    ) -> AsyncIterator[LLMEvent]:
        head, schemas = self._prefix()
        first, *rest = messages
        task = (
            "Schreibaufgabe des Systems, nicht vom Nutzer. Antworte nur mit dem verlangten Text, "
            f"ohne Werkzeuge und ohne Kurzzeilen.\n{system}\n\n{first['content']}"
        )
        return self._provider.stream(head, [{"role": "user", "content": task}, *rest], schemas)
