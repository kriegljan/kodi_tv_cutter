"""Output naming: clean titles, output paths, TMDB movie search.

Kodi's movie scraper finds files named ``Title (Year)`` most reliably, ideally in
a folder of the same name: ``<output>/Title (Year)/Title (Year).ts``.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

# TVHeadend default naming: "<title>-<channel><YYYY-MM-DD><HH-MM>"
_TVH_NAME = re.compile(r"^(?P<title>.+)-(?P<channel>[^-]*?)\s*(?P<date>\d{4}-\d{2}-\d{2})(?P<time>\d{2}-\d{2})?$")
_SUFFIXES = re.compile(r"\s*\((?:cut|geschnitten)\)(?:\s+\d+)?\s*$", re.IGNORECASE)
_BAD_CHARS = '/\\:*?"<>|'


def clean_title(name: str) -> str:
    """Title from a recording name: drops channel, date and time added by TVHeadend
    (``Cinderella Story-VOX2025-01-0110-45`` -> ``Cinderella Story``)."""
    name = os.path.splitext(os.path.basename(name))[0] if name.lower().endswith((".ts", ".mkv", ".mp4")) else name
    name = _SUFFIXES.sub("", name.replace("_", " ")).strip()
    m = _TVH_NAME.match(name)
    if m and m.group("title").strip():
        name = m.group("title")
    return re.sub(r"\s+", " ", name).strip(" -")


def safe_filename(name: str) -> str:
    name = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in name)
    return re.sub(r"\s+", " ", name).strip(" .") or "cut"


def build_output_path(recording: str, name: str, out_dir: str = "", subfolder: bool = False) -> str:
    """``<out_dir or recording dir>[/<name>]/<name><recording extension>``."""
    name = safe_filename(name)
    ext = os.path.splitext(recording)[1] or ".ts"
    if name.lower().endswith(ext.lower()):
        name = name[: -len(ext)]
    folder = out_dir or os.path.dirname(recording)
    if subfolder:
        folder = os.path.join(folder, name)
    return os.path.join(folder, name + ext)


def movie_name(title: str, year: str | int | None) -> str:
    return f"{title} ({year})" if year else title


# ------------------------------------------------------------------ TMDB
TMDB_SEARCH = "https://api.themoviedb.org/3/search/movie"
TMDB_IMAGE = "https://image.tmdb.org/t/p/w185"


@dataclass
class Movie:
    id: int
    title: str
    original_title: str
    year: str
    overview: str
    poster: str  # URL or ""

    @property
    def name(self) -> str:
        return movie_name(self.title, self.year)


def search_queries(title: str) -> list[str]:
    """The title, then shorter variants (TV titles often carry a subtitle:
    "Ice Age - Kollision voraus!" -> "Ice Age")."""
    queries = [title]
    for sep in (" - ", ": ", " – "):
        if sep in title:
            queries.append(title.split(sep)[0])
    plain = re.sub(r"[^\w\s]", " ", title)
    queries.append(re.sub(r"\s+", " ", plain).strip())
    seen, out = set(), []
    for q in queries:
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out


def clean_api_key(text: str) -> str:
    """The key from the settings without the spaces a remote control or a paste
    leaves in it (TMDB keys contain none). "" = no key: no TMDB search."""
    return "".join((text or "").split())


def read_key_file(path: str) -> str:
    """The key in *path*, "" if there is none."""
    try:
        with open(path, encoding="utf-8") as f:
            return clean_api_key(f.read())
    except (OSError, UnicodeDecodeError):
        return ""


def resolve_api_key(setting: str, bundled_file: str, kept_file: str) -> str:
    """The key for the TMDB search: the one in the settings; else - admin build only
    (devtools/pack.py --admin puts the owner's key into the add-on) - the bundled file,
    copied to *kept_file* in the add-on data, where it survives updates from the
    repository (whose zips have no key); else that copy. "" = none: no TMDB search."""
    key = clean_api_key(setting)
    if key:
        return key
    bundled = read_key_file(bundled_file)
    if not bundled:
        return read_key_file(kept_file)
    if read_key_file(kept_file) != bundled:
        try:
            os.makedirs(os.path.dirname(kept_file), exist_ok=True)
            with open(kept_file, "w", encoding="utf-8") as f:
                f.write(bundled + "\n")
            os.chmod(kept_file, 0o600)
        except OSError:
            pass                                 # the bundled key still works this time
    return bundled


def _http_get(url: str, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def tmdb_search(title: str, api_key: str, language: str = "de-DE", timeout: float = 10,
                fetch: Callable[[str, dict, float], dict] | None = None, limit: int = 20) -> list[Movie]:
    """Movies matching *title*. *api_key*: v3 API key or v4 read access token."""
    fetch = fetch or _http_get
    headers = {"Accept": "application/json"}
    base = {"language": language or "en-US", "include_adult": "false"}
    if api_key.startswith("eyJ"):            # JWT = read access token
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        base["api_key"] = api_key
    movies, seen = [], set()
    for query in search_queries(title):
        data = fetch(TMDB_SEARCH + "?" + urllib.parse.urlencode({**base, "query": query}), headers, timeout)
        for r in data.get("results", []):
            if r.get("id") in seen:
                continue
            seen.add(r.get("id"))
            movies.append(Movie(
                id=int(r.get("id", 0)), title=r.get("title") or r.get("original_title") or "",
                original_title=r.get("original_title") or "", year=(r.get("release_date") or "")[:4],
                overview=r.get("overview") or "",
                poster=TMDB_IMAGE + r["poster_path"] if r.get("poster_path") else ""))
        if movies:
            break                            # shorter variants only if nothing was found
    return movies[:limit]
