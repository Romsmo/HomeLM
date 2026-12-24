"""Startet den Player.

`things`, `items` oder `cat` gibt nur die Angaben zum Fernsteuern aus. `anlage <Adresse> <Name>`
trägt vor dem ersten Start die Anlage ein, auf der Musik laufen soll.
"""

import sys

from musicplayer.access import Access
from musicplayer.server import data_dir, main, remote_files
from musicplayer.store import MusicStore, first_amp

if sys.argv[1:2] == ["anlage"]:
    print(first_amp(MusicStore(data_dir() / "config.json"), sys.argv[2], sys.argv[3]))
elif len(sys.argv) > 1:
    data = data_dir()
    files = remote_files(Access(data), MusicStore(data / "config.json").config)
    print(files[sys.argv[1]], end="")
else:
    main()
