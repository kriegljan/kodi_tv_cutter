"""Non-ASCII file names under Kodi's ASCII/C locale.

Run the suite with ``./run_tests.sh`` to execute it both normally and with
``LC_ALL=C PYTHONCOERCECLOCALE=0 PYTHONUTF8=0`` (what Kodi's interpreter sees).
"""

import os
import sys
import tempfile
import unittest

import helpers
from helpers import FFMPEG, FFPROBE, requires_ffmpeg
from tvcutter import fsutil
from tvcutter.cutlist import Cut, CutList
from tvcutter.ffmpeg import build_copy_plan, run_plan
from tvcutter.frames import FrameCache
from tvcutter.probe import probe
from tvcutter.seek import KeyframeIndex
from tvcutter.sources import local_recordings, merge, tvh_recordings, PathMapping
from tvcutter.store import CutListStore, cut_output_path

NAME = "Dame, König, As, Spion – Ü.ts"


def has_surrogates(s: str) -> bool:
    return any(0xDC80 <= ord(c) <= 0xDCFF for c in s)


class FsUtil(unittest.TestCase):
    def test_roundtrip(self):
        self.assertEqual(fsutil.os_path("König"), "König".encode("utf-8"))
        # what os.listdir returns under an ASCII locale
        escaped = "König".encode("utf-8").decode("ascii", "surrogateescape")
        self.assertEqual(fsutil.os_path(escaped), "König".encode("utf-8"))
        self.assertEqual(fsutil.from_os(escaped), "König")
        self.assertEqual(fsutil.safe_text(escaped), "König")
        self.assertEqual(fsutil.argv(["ffprobe", escaped, 3]), [b"ffprobe", "König".encode(), b"3"])

    def test_environment_report(self):
        # informative: shows which environment the suite runs in
        print(f"\n  [fs encoding: {sys.getfilesystemencoding()}]", end="", file=sys.stderr)


class NonAsciiFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "Aufnahmen Ä")
        fsutil.makedirs(self.dir)
        self.rec = os.path.join(self.dir, NAME)
        fsutil.write_text(self.rec, "")

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_listing_gives_proper_unicode(self):
        recs = local_recordings(self.dir)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].title, NAME[:-3])
        self.assertFalse(has_surrogates(recs[0].path))
        self.assertTrue(fsutil.isfile(recs[0].path))

    def test_merge_with_tvh_dedups(self):
        entries = [{"disp_title": "Dame", "start": 1, "stop": 2, "filename": "/srv/" + NAME}]
        merged = merge(tvh_recordings(entries, PathMapping("/srv", self.dir)), local_recordings(self.dir))
        self.assertEqual([r.source for r in merged], ["tvh"])
        self.assertTrue(merged[0].accessible)

    def test_store_and_output_path(self):
        store = CutListStore(os.path.join(self.tmp.name, "store ö"))
        store.save(self.rec, CutList([Cut(1, 2)]))
        self.assertEqual(store.load(self.rec).cuts, [Cut(1, 2)])
        self.assertTrue(cut_output_path(self.rec).endswith(" (cut).ts"))


@requires_ffmpeg
class NonAsciiMedia(unittest.TestCase):
    """probe, keyframes, frame strip and cutting on a file with umlauts in its path."""

    def setUp(self):
        samples = [p for p in helpers.available_samples() if p.name.startswith("Ice Age")]
        if not samples:
            self.skipTest("Ice Age sample missing")
        self.tmp = tempfile.TemporaryDirectory()
        d = os.path.join(self.tmp.name, "Aufnahmen Ä")
        fsutil.makedirs(d)
        self.rec = os.path.join(d, NAME)
        os.symlink(fsutil.os_path(str(samples[0])), fsutil.os_path(self.rec))

    def tearDown(self):
        self.tmp.cleanup()

    def test_pipeline(self):
        info = probe(self.rec, FFPROBE)
        self.assertEqual(info.fps, 25)
        kf = KeyframeIndex(self.rec, FFPROBE, info.video_start_time, info.video_offset)
        self.assertGreater(kf.at_or_after(10.0), 9.0)
        frames = FrameCache(self.rec, info.fps, os.path.join(self.tmp.name, "frames ö"), kf, FFMPEG)
        paths = frames.ensure(250)
        self.assertTrue(all(fsutil.exists(p) for p in paths))
        out = cut_output_path(self.rec)
        plan = build_copy_plan(self.rec, [(0.0, 5.0), (10.0, 15.0)], out, ffmpeg=FFMPEG,
                               keyframes=kf, offset=info.video_offset)
        run_plan(plan)
        self.assertTrue(fsutil.isfile(out))
        self.assertGreater(probe(out, FFPROBE).duration, 8)


if __name__ == "__main__":
    unittest.main()
