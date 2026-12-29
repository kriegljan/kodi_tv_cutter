#!/usr/bin/env python3
"""End-to-end test of the add-on repository in a throwaway Kodi profile.

    scenario_repo.py WORKDIR        (the normal Kodi must not be running)

1. builds the repository for http://127.0.0.1:8770/ and serves it there
2. starts Kodi with HOME=WORKDIR/home: a copy of the real guisettings.xml (JSON-RPC
   on, unknown sources on), no add-ons, no add-on data - the real profile and the
   symlinked dev add-on are never touched (installing from a repository replaces the
   add-on folder, which in the real profile points into the project)
3. installs repository.tvcutter through Add-ons > Install from zip file (a file source
   with the repository URL, as a user adds it), lets Kodi read the repository and
   installs TV Cutter through the add-on browser (Program add-ons > TV Cutter > Install)
4. publishes a higher version and checks that Kodi updates TV Cutter by itself
5. starts the installed TV Cutter once, quits Kodi, stops the web server

Status (2026-12-25): verified that Kodi installs the repository add-on, reads the
repository and lists TV Cutter under Program add-ons. The automated clicks were
still being worked on (dialogs opened by builtins triggered from here got no focus;
the current version goes through Install from zip file and the add-on browser
instead) - not yet a passing run.
"""

import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import kodirpc
from build_repo import REPO_ID, REPO_VERSION, build
from pack import ROOT

PORT = 8770
URL = f"http://127.0.0.1:{PORT}/"
bad = 0


def rpc(method, params=None):
    r = kodirpc.call(method, params)
    return r.get("result", r.get("error"))


def report(step, ok, detail=""):
    global bad
    bad += not ok
    print(f"{step:58s} {'ok' if ok else '<-- WRONG'} {detail}", flush=True)


def wait_for(cond, timeout=30.0, step=0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = cond()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


def kodi_up():
    try:
        return kodirpc.call("JSONRPC.Ping", timeout=2).get("result") == "pong"
    except OSError:
        return False


def builtin(home, cmd, cleanup=True):
    """Run a Kodi builtin: temporary key -> builtin (JSON-RPC has no method for it).
    cleanup=False: keep the key until remove_launch_key() - reloading the keymaps while
    the builtin opens a dialog left that dialog without focus (it ignored all keys)."""
    km = home / ".kodi" / "userdata" / "keymaps" / "zz_repo_test.xml"
    km.parent.mkdir(parents=True, exist_ok=True)
    km.write_text(f"<keymap><global><keyboard><launch_app2_pc_icon>{cmd}</launch_app2_pc_icon>"
                  "</keyboard></global></keymap>")
    rpc("Input.ExecuteAction", {"action": "reloadkeymaps"})
    time.sleep(0.5)
    rpc("Input.ButtonEvent", {"button": "launch_app2_pc_icon", "keymap": "KB"})
    time.sleep(0.5)
    if cleanup:
        remove_launch_key(home)


def remove_launch_key(home):
    km = home / ".kodi" / "userdata" / "keymaps" / "zz_repo_test.xml"
    if km.exists():
        km.unlink()
        rpc("Input.ExecuteAction", {"action": "reloadkeymaps"})


def details(addon_id):
    r = rpc("Addons.GetAddonDetails", {"addonid": addon_id, "properties": ["version", "enabled", "path"]})
    return r.get("addon") if isinstance(r, dict) else None


def available(addon_id):
    """The repository's entry for *addon_id* (not installed yet), or None."""
    r = rpc("Addons.GetAddons", {"installed": False, "properties": ["version"]})
    for a in (r or {}).get("addons", []) if isinstance(r, dict) else []:
        if a["addonid"] == addon_id:
            return a
    return None


def focused_label():
    v = rpc("XBMC.GetInfoLabels", {"labels": ["ListItem.Label", "System.CurrentControl"]})
    return v["ListItem.Label"], v["System.CurrentControl"]


def walk_to(target, n=12):
    """Move down the focused list until *target* has the focus; None or what was seen."""
    seen = []
    for _ in range(n):
        label = focused_label()[0]
        if label == target:
            return None
        seen.append(label)
        rpc("Input.Down")
        time.sleep(0.4)
    win = rpc("GUI.GetProperties", {"properties": ["currentwindow"]})["currentwindow"]
    return f"'{target}' not found: window {win}, seen {seen}"


def install_from_zip():
    """Add-ons > Install from zip file > source "TV Cutter repo" (the repository URL,
    Kodi reads index.html as its file list) > repository.tvcutter-<v>.zip."""
    rpc("GUI.ActivateWindow", {"window": "addonbrowser", "parameters": ["addons://"]})
    time.sleep(2)
    for target in ("Install from zip file", "TV Cutter repo", f"{REPO_ID}-{REPO_VERSION}.zip"):
        problem = walk_to(target)
        if problem:
            return problem
        rpc("Input.Select")
        time.sleep(2.5)
    return None


def install_from_repository(name="TV Cutter"):
    """What a user does: Add-ons > Install from repository > TV Cutter Repository >
    Program add-ons > TV Cutter > Install. (The InstallAddon builtin, triggered from
    here, opened its "Add-on required" question without focus - it ignored all keys.)"""
    rpc("GUI.ActivateWindow", {"window": "addonbrowser", "parameters": [f"addons://{REPO_ID}/"]})
    time.sleep(2)
    for target in ("Program add-ons", name):
        problem = walk_to(target)
        if problem:
            return problem
        rpc("Input.Select")
        time.sleep(2)
    if not wait_for(lambda: focused_label()[1].startswith("Install"), 10, 0.3):
        return f"no Install button (focus {focused_label()})"
    rpc("Input.Select")
    return None


def main(work: Path):
    if kodi_up():
        sys.exit("Kodi is running - quit it first (this test starts its own Kodi)")
    if work.exists():
        shutil.rmtree(work)
    repo, home = work / "repo", work / "home"
    userdata = home / ".kodi" / "userdata"
    userdata.mkdir(parents=True)
    settings = (Path.home() / ".kodi" / "userdata" / "guisettings.xml").read_text(encoding="utf-8")
    settings = re.sub(r'<setting id="addons.unknownsources"[^>]*>[^<]*</setting>',
                      '<setting id="addons.unknownsources">true</setting>', settings)
    if "addons.unknownsources" not in settings:
        settings = settings.replace("</settings>", '    <setting id="addons.unknownsources">true</setting>\n</settings>')
    (userdata / "guisettings.xml").write_text(settings, encoding="utf-8")

    # a file source with the repository URL - what a user adds in Kodi's file manager
    (userdata / "sources.xml").write_text(
        '<sources><files><default pathversion="1"></default><source><name>TV Cutter repo</name>'
        f'<path pathversion="1">{URL}</path><allowsharing>true</allowsharing></source></files></sources>\n')
    build(URL, repo, [ROOT / "script.tvcutter"])
    with zipfile.ZipFile(repo / f"{REPO_ID}-{REPO_VERSION}.zip") as z:
        report("repository zip holds repository.tvcutter/addon.xml",
               f"{REPO_ID}/addon.xml" in z.namelist())
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1",
                               "--directory", str(repo)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    kodi = subprocess.Popen(["kodi"], env=dict(os.environ, HOME=str(home)),
                            stdout=open(work / "kodi-stdout.log", "w"), stderr=subprocess.STDOUT)
    try:
        report("throwaway Kodi started", bool(wait_for(kodi_up, 40)))
        time.sleep(5)
        problem = install_from_zip()
        report("Add-ons > Install from zip file > TV Cutter repo > repository zip", problem is None, problem or "")
        repo_addon = wait_for(lambda: details(REPO_ID), 20)
        report("repository add-on installed and enabled", bool(repo_addon and repo_addon["enabled"]), str(repo_addon))
        builtin(home, "UpdateAddonRepos")
        listed = wait_for(lambda: available("script.tvcutter"), 30, 1)
        report("Kodi lists TV Cutter from the repository", bool(listed), str(listed))
        problem = install_from_repository()
        report("Install from repository > TV Cutter > Install", problem is None, problem or "")
        installed = wait_for(lambda: (d := details("script.tvcutter")) and d["version"] == "0.5.1" and d, 40)
        report("TV Cutter 0.5.1 installed from the repository", bool(installed), str(installed))
        path = home / ".kodi" / "addons" / "script.tvcutter"
        report("installed as a real folder in the throwaway profile", path.is_dir() and not path.is_symlink())
        report("  no TMDB key in it (users enter their own)", not (path / "resources/tmdb_token").exists())
        for f in ("resources/language/resource.language.de_de/strings.po",
                  "resources/skins/default/1080i/script-tvcutter-keymapping.xml"):
            report(f"  contains {f}", (path / f).is_file())

        # a new version in the repository -> Kodi updates by itself
        newer = work / "newer" / "script.tvcutter"
        shutil.copytree(ROOT / "script.tvcutter", newer, ignore=shutil.ignore_patterns("__pycache__", "tmdb_token"))
        xml = (newer / "addon.xml").read_text(encoding="utf-8")
        (newer / "addon.xml").write_text(re.sub(r'(<addon[^>]*\sversion=")[^"]+', r"\g<1>0.5.99", xml, count=1),
                                         encoding="utf-8")
        build(URL, repo, [newer])
        builtin(home, "UpdateAddonRepos")
        updated = wait_for(lambda: (d := details("script.tvcutter")) and d["version"] == "0.5.99" and d, 60, 1)
        report("Kodi updated TV Cutter to 0.5.99 by itself", bool(updated), str(details("script.tvcutter")))

        rpc("Addons.ExecuteAddon", {"addonid": "script.tvcutter"})
        time.sleep(5)
        log = (home / ".kodi" / "temp" / "kodi.log").read_text(errors="replace")
        report("installed TV Cutter starts (no Python error)", "Error Contents" not in log
               and "script.tvcutter" in log)
        errors = [l for l in log.splitlines() if re.search(r"error|failed", l, re.I) and
                  re.search(r"repo|addon|checksum|hash|tvcutter", l, re.I)]
        report("no repository / add-on errors in the log", not errors, "\n    ".join([""] + errors[:8]))
    finally:
        try:
            rpc("Application.Quit")
        except OSError:
            pass
        try:
            kodi.wait(30)
        except subprocess.TimeoutExpired:
            kodi.kill()
        server.terminate()
    print(f"\n{bad} wrong")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve()))
