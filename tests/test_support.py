"""Unit tests for sending the logs (tvcutter/support.py) - no network."""

import io
import json
import unittest
import urllib.error
import urllib.parse

import helpers  # noqa: F401
from tvcutter.support import PASTE_URL, UploadError, addon_entries, build_report, issue_url, mask, upload


class Masking(unittest.TestCase):
    def test_secrets(self):
        self.assertEqual(mask("smb://tv:secret@nas/share x"), "smb://USER:PASSWORD@nas/share x")
        self.assertEqual(mask("<user>me</user><pass>pw</pass>"), "<user>USER</user><pass>PASSWORD</pass>")
        self.assertEqual(mask("GET /3/search/movie?api_key=0123abcd&query=x"),
                         "GET /3/search/movie?api_key=KEY&query=x")

    def test_paths_and_names_stay(self):
        text = "/storage/recordings/Pop Around the Clock/Elton John-3sat HD2025-12-3120-15.ts a@b"
        self.assertEqual(mask(text), text)


class KodiLog(unittest.TestCase):
    LOG = ("2026-12-29 10:00:00.000 T:1 info <general>: [script.tvcutter] editing x.ts\n"
           "2026-12-29 10:00:01.000 T:1 info <general>: [pvr.hts] something else\n"
           "2026-12-29 10:00:02.000 T:1 error <general>: EXCEPTION Thrown (PythonToCppException)\n"
           "Traceback (most recent call last):\n"
           '  File "/storage/.kodi/addons/script.tvcutter/default.py", line 1\n'
           "2026-12-29 10:00:03.000 T:1 error <general>: EXCEPTION in another add-on\n"
           '  File "/storage/.kodi/addons/plugin.video.x/main.py", line 9\n')

    def test_own_entries_with_tracebacks(self):
        entries = addon_entries(self.LOG, "script.tvcutter")
        self.assertEqual(len(entries), 2)
        self.assertTrue(entries[0].endswith("editing x.ts"))
        self.assertIn("Traceback (most recent call last):", entries[1])
        self.assertIn("script.tvcutter/default.py", entries[1])

    def test_newest_only(self):
        log = "".join(f"2026-12-29 10:00:{i:02d}.000 T:1 info <general>: [script.tvcutter] line {i}\n"
                      for i in range(10))
        self.assertEqual([e[-6:] for e in addon_entries(log, "script.tvcutter", limit=3)],
                         ["line 7", "line 8", "line 9"])


class Report(unittest.TestCase):
    def test_sections_in_order_and_masked(self):
        report = build_report(["TV Cutter 1.0 logs"], [("cut-1.log", "smb://u:p@h/x"), ("kodi.log", "entries")])
        self.assertEqual(report, "TV Cutter 1.0 logs\n\n===== cut-1.log\nsmb://USER:PASSWORD@h/x"
                                 "\n\n===== kodi.log\nentries")

    def test_too_long_keeps_the_newest_lines_then_leaves_out(self):
        long = "\n".join(f"line {i:05d}" for i in range(2000))             # ~22000 characters
        report = build_report(["head"], [("cut-1.log", long), ("kodi.log", "entries")], max_chars=5000)
        self.assertLessEqual(len(report), 5000 + 100)
        self.assertIn("[... older lines left out ...]", report)
        self.assertIn("line 01999", report)                                 # the end of the log stays
        self.assertNotIn("line 00000", report)
        self.assertIn("===== kodi.log: left out (the report is full)", report)


class Issue(unittest.TestCase):
    def test_new_issue_with_the_link(self):
        url = issue_url("https://paste.kodi.tv/abcdef", "0.5.5")
        base, query = url.split("?", 1)
        self.assertEqual(base, "https://github.com/kriegljan/kodi_tv_cutter/issues/new")
        fields = urllib.parse.parse_qs(query)
        self.assertEqual(fields["title"], ["Logs from TV Cutter 0.5.5"])
        self.assertTrue(fields["body"][0].startswith("Logs: https://paste.kodi.tv/abcdef\n"))
        self.assertLess(len(url), 300)                     # small enough for a readable QR code


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Upload(unittest.TestCase):
    def test_link(self):
        seen = []

        def opener(request, timeout):
            seen.append(request)
            return FakeResponse(json.dumps({"key": "abcdef"}).encode())
        self.assertEqual(upload("log text", "script.tvcutter: 1.0", opener=opener), PASTE_URL + "abcdef")
        request = seen[0]
        self.assertEqual(request.full_url, "https://paste.kodi.tv/documents")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, b"log text")
        self.assertEqual(request.get_header("User-agent"), "script.tvcutter: 1.0")   # nothing personal

    def test_refused_with_message(self):
        def opener(request, timeout):
            return FakeResponse(json.dumps({"message": "Document exceeds maximum length."}).encode())
        with self.assertRaisesRegex(UploadError, "maximum length"):
            upload("x", "ua", opener=opener)

    def test_http_error(self):
        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 413, "Payload Too Large", {},
                                         io.BytesIO(b'{"message": "Document exceeds maximum length."}'))
        with self.assertRaisesRegex(UploadError, "maximum length"):
            upload("x", "ua", opener=opener)

    def test_not_json(self):
        with self.assertRaises(UploadError):
            upload("x", "ua", opener=lambda request, timeout: FakeResponse(b"<html>"))


if __name__ == "__main__":
    unittest.main()
