#!/usr/bin/env python3
"""Build script.tvcutter-<version>.zip for Kodi's "Install from zip file".

    pack.py            public zip: no TMDB key (users enter their own in the settings)
    pack.py --admin    script.tvcutter-<version>-admin.zip for your own boxes: also has
                       tmdb_access.txt as resources/tmdb_token, used when the key setting
                       is empty - never publish it (not for build_repo.py either)
"""

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "script.tvcutter"
LICENSE = ROOT / "LICENSE"           # GPL-2.0 text, goes into every zip as LICENSE.txt
TMDB_KEY = ROOT / "tmdb_access.txt"   # the owner's TMDB key (not in the sources, admin zip only)
KEY_IN_ZIP = "resources/tmdb_token"
# tmdb_token: the dev add-on's symlink to TMDB_KEY - only zip_addon(key_file=...) adds a key
SKIP = {"__pycache__", ".pyc", ".pyo", "tmdb_token"}


def addon_version(addon_dir: Path) -> str:
    return re.search(r'<addon[^>]*\sversion="([^"]+)"', (addon_dir / "addon.xml").read_text(encoding="utf-8")).group(1)


def zip_addon(addon_dir: Path, target: Path, key_file: Path | None = None) -> Path:
    """Zip *addon_dir* as <addon id>/... (what Kodi installs) plus the license as
    LICENSE.txt; *key_file* (admin build only) goes in as resources/tmdb_token."""
    addon_id = re.search(r'<addon[^>]*\sid="([^"]+)"', (addon_dir / "addon.xml").read_text(encoding="utf-8")).group(1)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(addon_dir.rglob("*")):
            if f.is_file() and not any(part in SKIP or f.suffix in SKIP for part in f.parts):
                z.write(f, Path(addon_id) / f.relative_to(addon_dir))
        if LICENSE.is_file() and not (addon_dir / "LICENSE.txt").exists():
            z.write(LICENSE, f"{addon_id}/LICENSE.txt")
        if key_file is not None:
            z.write(key_file, f"{addon_id}/{KEY_IN_ZIP}")
    return target


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--admin", action="store_true", help=f"include {TMDB_KEY.name} (private zip)")
    args = ap.parse_args()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    version = addon_version(ADDON)
    if args.admin:
        key = TMDB_KEY.read_text(encoding="utf-8").strip() if TMDB_KEY.is_file() else ""
        if not key:
            sys.exit(f"{TMDB_KEY} missing or empty - put your TMDB API key or read access token there")
        print(zip_addon(ADDON, dist / f"script.tvcutter-{version}-admin.zip", key_file=TMDB_KEY))
        print("contains your TMDB key - for your own boxes only, never publish it")
    else:
        print(zip_addon(ADDON, dist / f"script.tvcutter-{version}.zip"))


if __name__ == "__main__":
    sys.exit(main())
