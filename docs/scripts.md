# Python-Skripte ohne Rechte

Kleine Programme, die etwas ausrechnen, auswürfeln oder auswählen und das Ergebnis zurückgeben. Du schreibst sie in der Verwaltung unter **Python-Skripte** oder lässt sie dir von Claude bauen (`docs/quick.md`). Benutzen kannst du sie in Quick-Responses und in Skills.

```python
import random

def main(anzahl: int = 2, name: str = ""):
    augen = [random.randint(1, 6) for _ in range(anzahl)]
    return {"text": f"{name} hat {sum(augen)} gewürfelt", "summe": sum(augen)}
```

- **Übergabewerte** sind die Angaben von `main`. Ohne Vorgabe ist ein Wert Pflicht. Mit `int`, `float`, `bool` oder `str` wandelt Cat ihn um und meldet falsche Angaben.
- **Ergebnis** ist, was `return` liefert: Text, Zahl oder ein einfaches dict. Ohne `main` gilt, was `print` ausgibt, und die Werte stehen in `daten`.
- Im Schritt "Python-Skript ausführen" setzt du Werte ein, auch Platzhalter wie `{zahl}`. Heißt das Ergebnis `wurf`, sagst du es mit `{wurf}`. Aus einem dict kommen zusätzlich `{wurf_summe}` und so weiter.

## Grenzen

Skripte laufen in der Sandbox (`docs/sandbox.md`): kein Internet, keine Geräte, keine Dateien von Cat, höchstens 15 Sekunden. Zwischen zwei Läufen bleibt nichts gespeichert. Schalten kann nur Cat selbst, mit einem eigenen Schritt.

Ein Skript, das noch benutzt wird, lässt sich nicht löschen. Ändern sich seine Übergabewerte so, dass ein Aufruf nicht mehr passt, lehnt Cat das Speichern ab.

Dateien: `backend/src/cat/scripts/`, `api_scripts.py`, `data/scripts.json`.
