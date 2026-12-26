"""Scene cut detection on the sample recordings: every verified programme
boundary (fixtures/cut_boundaries.json) must be found by snapping marks up to
1 s off, and must be a stop for the previous / next cut keys. The full
evaluation (every offset) is devtools/cut_eval.py."""

import json
import unittest

import helpers
from tvcutter.cutdetect import CutFinder, ThumbDecoder
from tvcutter.probe import probe
from tvcutter.repeat import audio_envelope
from tvcutter.seek import KeyframeIndex


@helpers.requires_ffmpeg
@unittest.skipUnless(helpers.available_samples(), "sample recordings not found ($TVCUTTER_SAMPLES)")
class CutDetectionSamples(unittest.TestCase):
    def test_verified_boundaries(self):
        data = json.loads((helpers.FIXTURES / "cut_boundaries.json").read_text(encoding="utf-8"))
        for name, rec in data["recordings"].items():
            path = str(helpers.SAMPLES / name)
            if not (helpers.SAMPLES / name).exists():
                continue
            info = probe(path, helpers.FFPROBE)
            kf = KeyframeIndex(path, helpers.FFPROBE, info.video_start_time, info.video_offset)
            env = audio_envelope(helpers.FFMPEG, path, kf, 0.0, info.duration + 5, nice=0)

            def audio(start, duration):
                a = int(round(start * 50))
                return env[a:a + int(round(duration * 50)) + 1]

            fps = int(info.fps)
            finder = CutFinder(info.fps, int(info.duration * info.fps) - 1,
                               ThumbDecoder(helpers.FFMPEG, path, kf, info.fps, nice=0, threads=0), audio)
            for b in rec["boundaries"]:
                n = b["frame"]
                ok = range(b["accept"][0], b["accept"][1] + 1) if "accept" in b else range(n, n + 1)
                for kind in b["kinds"]:
                    for off in (-1.0, -0.4, 0.0, 0.4, 1.0):
                        mark = n + int(round(off * fps))
                        with self.subTest(recording=name[:20], boundary=n, kind=kind, offset=off):
                            snap = finder.refine(mark, kind, 2 * fps)
                            self.assertIsNotNone(snap)
                            self.assertIn(snap.boundary, ok)
                with self.subTest(recording=name[:20], boundary=n, what="stop"):
                    stops = finder.index.stops(min(ok[0], n - 2), max(ok[-1], n + 2))
                    # a flash frame is one stop, on either side of it
                    self.assertTrue(any(s in ok or abs(s - n) <= 1 for s in stops), stops)


if __name__ == "__main__":
    unittest.main()
