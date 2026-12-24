"""Startet den Player. `things`, `items` oder `cat` gibt nur die Angaben zum Fernsteuern aus."""

import sys

from musicplayer.access import Access
from musicplayer.server import data_dir, main, remote_files
from musicplayer.store import MusicStore

if len(sys.argv) > 1:
    data = data_dir()
    files = remote_files(Access(data), MusicStore(data / "config.json").config)
    print(files[sys.argv[1]], end="")
else:
    main()
