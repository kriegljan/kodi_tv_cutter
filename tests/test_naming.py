import os
import tempfile
import unittest
import urllib.parse

import helpers  # noqa: F401
from tvcutter.naming import (build_output_path, clean_api_key, clean_title, movie_name, resolve_api_key,
                             safe_filename, search_queries, tmdb_search)


class CleanTitle(unittest.TestCase):
    def test_samples(self):
        self.assertEqual(clean_title("Cinderella Story-VOX2025-01-0110-45.ts"), "Cinderella Story")
        self.assertEqual(clean_title("Dame, König, As, Spion-Das Erste2025-08-0302-45"), "Dame, König, As, Spion")
        self.assertEqual(clean_title("Ice Age - Kollision voraus!-kabel eins2025-06-1720-14"),
                         "Ice Age - Kollision voraus!")

    def test_tvheadend_title_unchanged(self):
        self.assertEqual(clean_title("Cinderella Story"), "Cinderella Story")
        self.assertEqual(clean_title("2001: Odyssee im Weltraum"), "2001: Odyssee im Weltraum")

    def test_cut_suffix_and_underscores(self):
        self.assertEqual(clean_title("Ice_Age (cut) 2"), "Ice Age")


class ApiKey(unittest.TestCase):
    def test_spaces_from_remote_or_paste_removed(self):
        self.assertEqual(clean_api_key("  0123 4567\t89ab \n"), "0123456789ab")

    def test_no_key(self):
        self.assertEqual(clean_api_key(""), "")
        self.assertEqual(clean_api_key("   "), "")


class AdminKey(unittest.TestCase):
    """Admin build: the owner's key file in the add-on, used when the setting is empty
    and kept in the add-on data (updates from the repository have no key file)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bundled = os.path.join(self.tmp.name, "addon", "resources", "tmdb_token")
        self.kept = os.path.join(self.tmp.name, "addon_data", "script.tvcutter", "tmdb_token")
        os.makedirs(os.path.dirname(self.bundled))

    def bundle(self, key):
        with open(self.bundled, "w", encoding="utf-8") as f:
            f.write(key)

    def test_public_build_no_key(self):
        self.assertEqual(resolve_api_key("", self.bundled, self.kept), "")
        self.assertFalse(os.path.exists(self.kept))

    def test_setting_wins(self):
        self.bundle("admin\n")
        self.assertEqual(resolve_api_key(" mine ", self.bundled, self.kept), "mine")

    def test_bundled_key_used_and_survives_an_update(self):
        self.bundle(" eyJadmin.x.y \n")
        self.assertEqual(resolve_api_key("", self.bundled, self.kept), "eyJadmin.x.y")
        os.unlink(self.bundled)                     # update from the repository: zip without key
        self.assertEqual(resolve_api_key("", self.bundled, self.kept), "eyJadmin.x.y")

    def test_new_admin_key_replaces_the_kept_one(self):
        self.bundle("old")
        resolve_api_key("", self.bundled, self.kept)
        self.bundle("new")
        self.assertEqual(resolve_api_key("", self.bundled, self.kept), "new")
        os.unlink(self.bundled)
        self.assertEqual(resolve_api_key("", self.bundled, self.kept), "new")

    def test_unwritable_add_on_data_still_uses_the_bundled_key(self):
        self.bundle("admin")
        blocker = os.path.join(self.tmp.name, "file")
        open(blocker, "w").close()
        self.assertEqual(resolve_api_key("", self.bundled, os.path.join(blocker, "tmdb_token")), "admin")


class OutputPath(unittest.TestCase):
    def test_next_to_recording(self):
        self.assertEqual(build_output_path("/rec/a.ts", "Cinderella Story (2004)"), "/rec/Cinderella Story (2004).ts")

    def test_folder_per_movie(self):
        self.assertEqual(build_output_path("/rec/a.ts", "Cinderella Story (2004)", "/media/Filme", True),
                         os.path.join("/media/Filme", "Cinderella Story (2004)", "Cinderella Story (2004).ts"))

    def test_unsafe_characters(self):
        self.assertEqual(safe_filename('AC/DC: "Live"?'), "AC_DC_ _Live__")
        self.assertEqual(build_output_path("/r/x.ts", "Film.ts"), "/r/Film.ts")

    def test_movie_name(self):
        self.assertEqual(movie_name("Ice Age 5", "2016"), "Ice Age 5 (2016)")
        self.assertEqual(movie_name("Unbekannt", ""), "Unbekannt")


class Tmdb(unittest.TestCase):
    RESULT = {"results": [
        {"id": 11, "title": "Cinderella Story", "original_title": "A Cinderella Story",
         "release_date": "2004-07-16", "poster_path": "/p.jpg", "overview": "Sam ..."},
        {"id": 12, "title": "Cinderella Story 2", "original_title": "Another Cinderella Story",
         "release_date": "", "poster_path": None, "overview": ""}]}

    def fetch(self, responses):
        calls = []

        def f(url, headers, timeout):
            calls.append((url, headers))
            q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["query"][0]
            return responses.get(q, {"results": []})
        return f, calls

    def test_parse_and_api_key(self):
        f, calls = self.fetch({"Cinderella Story": self.RESULT})
        movies = tmdb_search("Cinderella Story", "abc123", "de-DE", fetch=f)
        self.assertEqual([m.name for m in movies], ["Cinderella Story (2004)", "Cinderella Story 2"])
        self.assertEqual(movies[0].poster, "https://image.tmdb.org/t/p/w185/p.jpg")
        q = urllib.parse.parse_qs(urllib.parse.urlparse(calls[0][0]).query)
        self.assertEqual((q["api_key"][0], q["language"][0]), ("abc123", "de-DE"))
        self.assertNotIn("Authorization", calls[0][1])

    def test_read_access_token_as_bearer(self):
        f, calls = self.fetch({"X": self.RESULT})
        tmdb_search("X", "eyJhbGciOi.token", fetch=f)
        self.assertEqual(calls[0][1]["Authorization"], "Bearer eyJhbGciOi.token")
        self.assertNotIn("api_key", calls[0][0])

    def test_fallback_to_shorter_title(self):
        f, calls = self.fetch({"Ice Age": self.RESULT})
        movies = tmdb_search("Ice Age - Kollision voraus!", "k", fetch=f)
        self.assertEqual(len(movies), 2)
        self.assertEqual(len(calls), 2)

    def test_queries(self):
        self.assertEqual(search_queries("Ice Age - Kollision voraus!"),
                         ["Ice Age - Kollision voraus!", "Ice Age", "Ice Age Kollision voraus"])


if __name__ == "__main__":
    unittest.main()
