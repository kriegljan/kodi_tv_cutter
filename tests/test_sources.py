import os
import tempfile
import time
import unittest

import helpers  # noqa: F401
from tvcutter import fsutil
from tvcutter.sources import PathMapping, local_recordings, merge, tvh_find, tvh_recordings


def touch(path, mtime):
    fsutil.makedirs(os.path.dirname(path))
    fsutil.write_text(path, "")
    os.utime(fsutil.os_path(path), (mtime, mtime))


class Sources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        now = time.time()
        # two TVH recordings (also on disk), two local-only files
        self.cind = os.path.join(self.dir, "Cinderella Story-VOX2025-01-0110-45.ts")
        self.dame = os.path.join(self.dir, "sub", "Dame, König, As, Spion-Das Erste2025-08-0302-45.ts")
        self.ice = os.path.join(self.dir, "Ice Age - Kollision voraus!-kabel eins2025-06-1720-14.ts")
        self.old = os.path.join(self.dir, "old.mkv")
        touch(self.cind, now - 100)
        touch(self.dame, now - 50)
        touch(self.ice, now - 10)
        touch(self.old, now - 10_000)
        touch(os.path.join(self.dir, "notes.txt"), now)
        touch(os.path.join(self.dir, ".hidden.ts"), now)
        self.entries = [
            {"disp_title": "Cinderella Story", "channelname": "VOX", "start": 1735724700,
             "stop": 1735732000, "filename": "/srv/tvh" + self.cind[len(self.dir):]},
            {"disp_title": "Dame, König, As, Spion", "channelname": "Das Erste HD", "start": 1754181900,
             "stop": 1754190000, "filename": "/srv/tvh" + self.dame[len(self.dir):]},
            {"disp_title": "Gone", "channelname": "ZDF", "start": 1700000000, "stop": 1700003600,
             "filename": "/srv/tvh/gone.ts"},
        ]
        self.mapping = PathMapping("/srv/tvh", self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_tvh_find_by_mapped_path(self):
        entries = [dict(e, uuid=f"u{i}") for i, e in enumerate(self.entries)]
        self.assertEqual(tvh_find(entries, self.dame, self.mapping), "u1")
        self.assertIsNone(tvh_find(entries, self.ice, self.mapping))        # local only
        self.assertIsNone(tvh_find(self.entries, self.dame, self.mapping))  # no uuid: nothing to remove

    def test_tvh_sorted_newest_first_and_mapped(self):
        recs = tvh_recordings(self.entries, self.mapping)
        self.assertEqual([r.title for r in recs], ["Dame, König, As, Spion", "Cinderella Story", "Gone"])
        self.assertEqual(recs[0].path, self.dame)
        self.assertEqual(recs[0].channel, "Das Erste HD")
        self.assertFalse(recs[2].accessible)

    def test_local_scan(self):
        recs = local_recordings(self.dir)
        self.assertEqual([os.path.basename(r.path) for r in recs],
                         [os.path.basename(p) for p in (self.ice, self.dame, self.cind, self.old)])

    def test_merge_tvh_first_no_duplicates(self):
        merged = merge(tvh_recordings(self.entries, self.mapping), local_recordings(self.dir))
        self.assertEqual([(r.source, r.title) for r in merged], [
            ("tvh", "Dame, König, As, Spion"), ("tvh", "Cinderella Story"), ("tvh", "Gone"),
            ("local", "Ice Age - Kollision voraus!-kabel eins2025-06-1720-14"), ("local", "old")])

    def test_merge_dedup_by_name_without_mapping(self):
        # TVH reports a path from another machine; same file name -> still a duplicate
        merged = merge(tvh_recordings(self.entries), local_recordings(self.dir))
        self.assertEqual([r.source for r in merged], ["tvh", "tvh", "tvh", "local", "local"])

    def test_missing_folder(self):
        self.assertEqual(local_recordings(os.path.join(self.dir, "nope")), [])
        self.assertEqual(local_recordings(""), [])


if __name__ == "__main__":
    unittest.main()
