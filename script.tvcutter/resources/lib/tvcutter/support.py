"""Sending TV Cutter's logs to the developer (settings > Help), the way Team Kodi's
"Kodi Logfile Uploader" (script.kodi.loguploader) does it: the text goes to
paste.kodi.tv - Team Kodi's paste service, no account needed - and the user passes
on the link it returns as a GitHub issue (kodiui/send_logs.py shows the link and a
QR code that opens a new issue with the link filled in; no e-mail address: the
developer's public GitHub address is a noreply one).

Sent: TV Cutter's own cut logs (profile/logs, the newest MAX_CUT_LOGS) and its
entries from kodi.log / kodi.old.log (entries that mention script.tvcutter,
tracebacks included). Masked like the Logfile Uploader does - user:password@ in
URLs, <user>/<pass> values - and TMDB keys (api_key=...). Recording names and folder
paths stay: they are what the developer needs (the confirmation says so).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Sequence

PASTE_URL = "https://paste.kodi.tv/"
ISSUES = "github.com/kriegljan/kodi_tv_cutter/issues"      # shown to the user
MAX_CHARS = 400_000       # hastebin's default document limit
MAX_CUT_LOGS = 3
MAX_KODI_ENTRIES = 1500   # per kodi.log file
ENTRY_START = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
SECRETS = (
    (re.compile(r"//[^/\s:@]+:[^/\s@]+@"), "//USER:PASSWORD@"),
    (re.compile(r"<user>.+?</user>"), "<user>USER</user>"),
    (re.compile(r"<pass>.+?</pass>"), "<pass>PASSWORD</pass>"),
    (re.compile(r"(api_key=)[^&\s\"']+"), r"\1KEY"),
)


class UploadError(Exception):
    pass


def mask(text: str) -> str:
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text


def addon_entries(kodi_log: str, addon_id: str, limit: int = MAX_KODI_ENTRIES) -> list[str]:
    """The newest *limit* entries of a kodi.log text that mention *addon_id*. An entry
    is a timestamped line plus the lines after it without a timestamp (tracebacks)."""
    entries, current = [], []
    for line in kodi_log.splitlines():
        if ENTRY_START.match(line) and current:
            entries.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        entries.append("\n".join(current))
    return [e for e in entries if addon_id in e][-limit:]


def build_report(header: Sequence[str], sections: Sequence[tuple[str, str]], max_chars: int = MAX_CHARS) -> str:
    """*header* lines, then *sections* (title, text), most important first, masked.
    A section that does not fit any more keeps its end (the newest lines); the ones
    after it are left out."""
    report = mask("\n".join(header))
    for title, text in sections:
        head = f"\n\n===== {title}\n"
        text = mask(text)
        room = max_chars - len(report) - len(head)
        if room < 500:
            report += f"\n\n===== {title}: left out (the report is full)"
            continue
        if len(text) > room:
            text = "[... older lines left out ...]\n" + text[-(room - 40):]
        report += head + text
    return report


def issue_url(paste_link: str, version: str) -> str:
    """A new GitHub issue with the log link filled in (the QR code's target)."""
    return f"https://{ISSUES}/new?" + urllib.parse.urlencode({
        "title": f"Logs from TV Cutter {version}",
        "body": f"Logs: {paste_link}\n\nWhat happened:\n"})


def upload(text: str, user_agent: str, timeout: float = 20, opener=urllib.request.urlopen) -> str:
    """Post *text* to paste.kodi.tv, return the link. UploadError if the service
    refuses it; network errors (no connection) pass through as URLError/OSError."""
    request = urllib.request.Request(PASTE_URL + "documents", data=text.encode("utf-8"), method="POST",
                                     headers={"User-Agent": user_agent,
                                              "Content-Type": "text/plain; charset=utf-8"})
    try:
        with opener(request, timeout=timeout) as response:
            answer = response.read()
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read().decode("utf-8", "replace")).get("message")
        except Exception:
            message = None
        finally:
            e.close()
        raise UploadError(message or f"HTTP {e.code}") from e
    try:
        data = json.loads(answer.decode("utf-8", "replace"))
    except ValueError:
        raise UploadError("unexpected answer from paste.kodi.tv") from None
    if isinstance(data, dict) and data.get("key"):
        return PASTE_URL + str(data["key"])
    message = data.get("message") if isinstance(data, dict) else None
    raise UploadError(message or "no link in the answer of paste.kodi.tv")
