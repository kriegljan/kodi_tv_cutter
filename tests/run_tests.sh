#!/bin/sh
# Run the suite twice: normal locale, and Kodi's environment (C locale, ASCII
# filesystem encoding - Kodi 21 starts its embedded Python like that).
cd "$(dirname "$0")" || exit 1
set -e
echo "=== normal locale"
python3 -m unittest "$@"
echo "=== Kodi environment (LC_ALL=C, ASCII filesystem encoding)"
env -u LANG LC_ALL=C PYTHONCOERCECLOCALE=0 PYTHONUTF8=0 python3 -m unittest "$@"
