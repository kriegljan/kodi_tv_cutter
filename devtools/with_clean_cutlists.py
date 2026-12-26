#!/usr/bin/env python3
"""Run a devtools scenario with TV Cutter's cut lists (and own keys) moved aside.

The editor starts with empty cut lists; afterwards an editor left open is closed
first, then the user's cut lists come back unchanged.

    with_clean_cutlists.py scenario_remote.py Cinderella MUSIC.mp3
"""

import os
import runpy
import sys

from scenario_keys import KEYS, move_cutlists_aside, restore_cutlists

if __name__ == "__main__":
    moved_keys = os.path.exists(KEYS)
    if moved_keys:
        os.rename(KEYS, KEYS + ".scenario-backup")
    move_cutlists_aside()
    code = 0
    try:
        sys.argv = sys.argv[1:]
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as e:
        code = e.code or 0
    finally:
        try:
            restore_cutlists()
        finally:
            if moved_keys:
                os.replace(KEYS + ".scenario-backup", KEYS)
    sys.exit(code)
