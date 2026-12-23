"""Einen ESPHome-Satelliten (z. B. Echo Dot mit techo5) auf der Kommandozeile eintragen.

Auf dem Server:

    cd /srv/homelm
    docker compose exec backend python -m cat.esphome.setup kueche-dot Küche 192.168.0.60

Der Geräteschlüssel wird verdeckt abgefragt und nicht angezeigt. Cat verbindet sich nach wenigen
Sekunden von selbst, ein Neustart ist nicht nötig.
"""

import argparse
import getpass

from cat.config import get_settings
from cat.esphome.store import DEFAULT_PORT, DeviceStore, EsphomeDevice, StoreError


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("id", help="Kennung, z. B. kueche-dot (a-z, 0-9, - und _)")
    parser.add_argument("room", help="Raum, wie in der Geräte-Allowlist, z. B. Küche")
    parser.add_argument("host", help="feste IP-Adresse des Geräts im Heimnetz")
    parser.add_argument("--name", default="", help="Anzeigename (Standard: die Kennung)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    settings = get_settings()
    store = DeviceStore(settings.esphome_file, settings.esphome_keys_dir)
    device = EsphomeDevice(args.id, args.name, args.room, args.host, args.port)
    try:
        key = getpass.getpass("Geräteschlüssel (Eingabe bleibt unsichtbar): ")
        saved = store.save(device, key)
    except StoreError as exc:
        parser.error(str(exc))
    print(f"Satellit '{saved.id}' (Raum {saved.room}, {saved.host}) eingetragen.")


if __name__ == "__main__":
    main()
