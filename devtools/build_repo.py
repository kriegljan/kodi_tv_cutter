#!/usr/bin/env python3
"""Build an (unofficial) Kodi add-on repository for TV Cutter: a folder of static
files any web server can host (GitHub Pages, own server, NAS in the home network).

    build_repo.py URL [--out DIR] [ADDON_DIR ...]

URL is where the folder will be reachable, e.g. https://example.github.io/tvcutter-repo/
(it is built into the repository add-on - a different URL needs a new build and a
new repository add-on version). Default ADDON_DIR: script.tvcutter.

Layout (what Kodi expects for <datadir zip="true">):

    index.html                          links for Kodi's "Install from zip file" via a web source
    repository.tvcutter-<v>.zip         the repository add-on, installed once from zip
    addons.xml, addons.xml.md5          all add-ons' addon.xml; Kodi compares versions -> updates
    <id>/<id>-<version>.zip (+ .sha256) the add-ons
    <id>/changelog-<version>.txt        shown by Kodi before an update
    <id>/<icon path from addon.xml>     icons Kodi shows while browsing the repository
"""

import argparse
import hashlib
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from pack import KEY_IN_ZIP, ROOT, addon_version, zip_addon

REPO_ID = "repository.tvcutter"
REPO_VERSION = "1.0.0"       # raise when the URL or this template changes
REPO_NAME = "TV Cutter Repository"


def repository_addon_xml(url: str) -> str:
    url = url.rstrip("/") + "/"
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<addon id="{REPO_ID}" name="{REPO_NAME}" version="{REPO_VERSION}" provider-name="tvcutter">
	<extension point="xbmc.addon.repository" name="{REPO_NAME}">
		<dir>
			<info compressed="false">{url}addons.xml</info>
			<checksum>{url}addons.xml.md5</checksum>
			<datadir zip="true">{url}</datadir>
			<hashes>sha256</hashes>
		</dir>
	</extension>
	<extension point="xbmc.addon.metadata">
		<summary lang="en_GB">Updates for TV Cutter</summary>
		<summary lang="de_DE">Updates für TV Cutter</summary>
		<description lang="en_GB">Installs TV Cutter and keeps it up to date.</description>
		<description lang="de_DE">Installiert TV Cutter und hält es aktuell.</description>
		<platform>all</platform>
		<assets>
			<icon>icon.png</icon>
		</assets>
	</extension>
</addon>
'''


def addon_id(addon_dir: Path) -> str:
    return re.search(r'<addon[^>]*\sid="([^"]+)"', (addon_dir / "addon.xml").read_text(encoding="utf-8")).group(1)


def assets(addon_dir: Path) -> list:
    """Icon/fanart/screenshot paths named in <assets>."""
    xml = (addon_dir / "addon.xml").read_text(encoding="utf-8")
    block = re.search(r"<assets>(.*?)</assets>", xml, re.S)
    return re.findall(r">([^<>]+)</", block.group(1)) if block else []


def latest_changelog(addon_dir: Path) -> str:
    log = addon_dir / "changelog.txt"
    if not log.is_file():
        return ""
    text = log.read_text(encoding="utf-8")
    return re.split(r"\n\s*\n(?=v\d)", text, maxsplit=1)[0].strip() + "\n"   # first version block


def publish(addon_dir: Path, out: Path) -> str:
    """Zip one add-on into out/<id>/ with checksum, changelog and icons; returns its addon.xml."""
    aid, version = addon_id(addon_dir), addon_version(addon_dir)
    folder = out / aid
    folder.mkdir(parents=True, exist_ok=True)
    target = zip_addon(addon_dir, folder / f"{aid}-{version}.zip")
    with zipfile.ZipFile(target) as z:     # the repository is public: never the owner's TMDB key
        if any(n.endswith("/" + KEY_IN_ZIP) for n in z.namelist()):
            sys.exit(f"{target} contains a TMDB key - not publishing it")
    (folder / f"{target.name}.sha256").write_text(hashlib.sha256(target.read_bytes()).hexdigest() + "\n")
    changelog = latest_changelog(addon_dir)
    if changelog:
        (folder / f"changelog-{version}.txt").write_text(changelog, encoding="utf-8")
    for asset in assets(addon_dir):
        if (addon_dir / asset).is_file():
            (folder / asset).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(addon_dir / asset, folder / asset)
    xml = (addon_dir / "addon.xml").read_text(encoding="utf-8")
    return re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", xml).strip()


def build(url: str, out: Path, addon_dirs: list) -> None:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    entries = []
    with tempfile.TemporaryDirectory() as tmp:
        repo_dir = Path(tmp) / REPO_ID
        repo_dir.mkdir()
        (repo_dir / "addon.xml").write_text(repository_addon_xml(url), encoding="utf-8")
        icon = ROOT / "script.tvcutter" / "resources" / "icon.png"
        if icon.is_file():
            shutil.copyfile(icon, repo_dir / "icon.png")
        entries.append(publish(repo_dir, out))
    for d in addon_dirs:
        entries.append(publish(d, out))
    addons_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<addons>\n'
                  + "\n".join(entries) + "\n</addons>\n")
    (out / "addons.xml").write_text(addons_xml, encoding="utf-8")
    (out / "addons.xml.md5").write_text(hashlib.md5(addons_xml.encode("utf-8")).hexdigest() + "\n")
    repo_zip = f"{REPO_ID}-{REPO_VERSION}.zip"
    shutil.copyfile(out / REPO_ID / repo_zip, out / repo_zip)
    (out / "index.html").write_text(
        f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>{REPO_NAME}</title></head><body>\n'
        f'<h1>{REPO_NAME}</h1>\n<p><a href="{repo_zip}">{repo_zip}</a></p>\n</body></html>\n', encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("addon_dirs", nargs="*", type=Path, default=[ROOT / "script.tvcutter"])
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "repo")
    args = ap.parse_args()
    if not re.match(r"https?://", args.url):
        sys.exit("URL must start with http:// or https://")
    build(args.url, args.out, args.addon_dirs)
    for f in sorted(args.out.rglob("*")):
        if f.is_file():
            print(f.relative_to(args.out))


if __name__ == "__main__":
    main()
