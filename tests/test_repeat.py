import random
import time
import unittest

import helpers  # noqa: F401
from tvcutter.seek import KeyframeIndex
from tvcutter.repeat import (best_matching_frame, correlate, decimate, envelope_command,
                             find_repeat, parse_envelope)

RATE = 50


def movie(seconds, seed):
    """Synthetic loudness envelope in dB: speech-like random walk with pauses."""
    rnd = random.Random(seed)
    v, out = -30.0, []
    for _ in range(int(seconds * RATE)):
        v = max(-60.0, min(-10.0, v + rnd.gauss(0, 2.5)))
        out.append(v if rnd.random() > 0.05 else -70.0)
    return out


def noisy(values, seed, sigma=1.5):
    rnd = random.Random(seed)
    return [v + rnd.gauss(0, sigma) for v in values]


class Correlation(unittest.TestCase):
    def test_exact_position(self):
        signal = movie(30, 1)
        template = signal[500:900]
        scores = correlate(template, signal)
        self.assertEqual(max(range(len(scores)), key=scores.__getitem__), 500)
        self.assertAlmostEqual(max(scores), 1.0, places=6)

    def test_flat_template(self):
        self.assertEqual(correlate([1.0] * 10, list(range(100))), [])

    def test_decimate(self):
        self.assertEqual(decimate([1, 3, 5, 7, 9], 2), [2, 6])


class FindRepeat(unittest.TestCase):
    def test_repeat_found(self):
        """After the ad the last 81 s before the break are shown again."""
        film = movie(600, 2)
        cut_at = 300 * RATE                      # break after 300 s of film
        before = film[:cut_at]
        repeat_len = 81 * RATE
        after = noisy(film[cut_at - repeat_len:], 3)  # repeat, then the film continues
        m = find_repeat(before, after, RATE)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(m.repeat_end, 81.0, delta=1 / RATE)
        self.assertGreater(m.score, 0.9)

    def test_no_repeat(self):
        film = movie(600, 4)
        cut_at = 300 * RATE
        m = find_repeat(film[:cut_at], film[cut_at:], RATE)
        self.assertIsNone(m)

    def test_unrelated_content(self):
        m = find_repeat(movie(60, 5), movie(180, 6), RATE)
        self.assertIsNone(m)

    def test_fast_enough_for_raspberry_pi(self):
        """180 s search must stay far below a second here (Pi 3 is ~10x slower)."""
        film = movie(400, 7)
        before, after = film[:200 * RATE], film[200 * RATE - 60 * RATE:]
        t0 = time.perf_counter()
        find_repeat(before, after[:180 * RATE], RATE)
        self.assertLess(time.perf_counter() - t0, 0.5)


class Frames(unittest.TestCase):
    def test_best_matching_frame(self):
        ref = bytes(range(0, 200, 2))
        cands = [bytes(100), bytes(x + 3 for x in ref), bytes(255 for _ in range(100))]
        self.assertEqual(best_matching_frame(ref, cands)[0], 1)


class FfmpegIO(unittest.TestCase):
    def test_parse_envelope(self):
        text = ("frame:0    pts:0       pts_time:0\nlavfi.astats.Overall.RMS_level=-25.31\n"
                "frame:1    pts:160     pts_time:0.02\nlavfi.astats.Overall.RMS_level=-inf\n"
                "frame:2    pts:320     pts_time:0.04\nlavfi.astats.Overall.RMS_level=-120.0\n")
        self.assertEqual(parse_envelope(text), [-25.31, -90.0, -90.0])

    def test_envelope_command_exact_seek(self):
        kf = KeyframeIndex("/a b.ts", video_offset=0.05)
        kf.add([0.0, 11.0, 13.0])
        argv = envelope_command("ffmpeg", "/a b.ts", kf, 12.5, 9.0)
        self.assertEqual(argv[argv.index("-ss") + 1], "10.55000")   # keyframe 11 - 0.5 + offset
        af = argv[argv.index("-af") + 1]
        self.assertTrue(af.startswith("atrim=start=2.00000:duration=9.000,asetpts=PTS-STARTPTS,"))
        self.assertIn("asetnsamples=n=160", af)
        self.assertIn("/a b.ts", argv)


if __name__ == "__main__":
    unittest.main()
