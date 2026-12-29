"""Packaging: the public zip and the repository never contain a TMDB key; only the
admin zip (pack.py --admin) carries the owner's key file."""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import helpers

sys.path.insert(0, str(helpers.ROOT / "devtools"))
import build_repo  # noqa: E402
import pack  # noqa: E402


class Packaging(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp))
        self.addon = self.tmp / "script.tvcutter"
        (self.addon / "resources").mkdir(parents=True)
        (self.addon / "addon.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<addon id="script.tvcutter" name="TV Cutter" '
            'version="9.9.9" provider-name="t">\n</addon>\n', encoding="utf-8")
        (self.addon / "resources" / "settings.xml").write_text("<settings/>", encoding="utf-8")
        # the dev add-on's symlink to the owner's key, here a plain file
        (self.addon / "resources" / "tmdb_token").write_text("eyJdev\n", encoding="utf-8")
        self.key = self.tmp / "tmdb_access.txt"
        self.key.write_text("eyJadmin.x.y\n", encoding="utf-8")

    def names(self, path):
        with zipfile.ZipFile(path) as z:
            return z.namelist()

    def test_public_zip_has_no_key(self):
        names = self.names(pack.zip_addon(self.addon, self.tmp / "public.zip"))
        self.assertIn("script.tvcutter/resources/settings.xml", names)
        self.assertIn("script.tvcutter/LICENSE.txt", names)                # GPL text in every zip
        self.assertFalse([n for n in names if "tmdb_token" in n])

    def test_admin_zip_has_the_owners_key(self):
        target = pack.zip_addon(self.addon, self.tmp / "admin.zip", key_file=self.key)
        with zipfile.ZipFile(target) as z:
            self.assertEqual(z.read("script.tvcutter/resources/tmdb_token"), b"eyJadmin.x.y\n")
            self.assertEqual([n for n in z.namelist() if "tmdb_token" in n], ["script.tvcutter/resources/tmdb_token"])

    def test_repository_has_no_key(self):
        out = self.tmp / "repo"
        build_repo.build("https://example.org/repo/", out, [self.addon])
        zips = list(out.rglob("*.zip"))
        self.assertTrue(any(z.name == "script.tvcutter-9.9.9.zip" for z in zips))
        for z in zips:
            self.assertFalse([n for n in self.names(z) if "tmdb_token" in n], z.name)
            self.assertTrue([n for n in self.names(z) if n.endswith("/LICENSE.txt")], z.name)


if __name__ == "__main__":
    unittest.main()
