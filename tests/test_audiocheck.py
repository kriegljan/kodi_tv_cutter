"""Unit tests for the sound check's pure parts (tvcutter/audiocheck.py) - no ffmpeg needed."""

import math
import unittest
from array import array

import helpers  # noqa: F401
from tvcutter.audiocheck import (INCONCLUSIVE, LEAD_LIMIT, OK, SUSPECT, AudioCheck, Coverage, Decoded, Window,
                                 audio_lead, coverage, judge, level_db, packet_list, parse_packets, plays,
                                 sample_windows)


def ac3(start, end, step=0.032):
    """Packets of a gapless AC3 track from *start* to *end* seconds."""
    n = int(round((end - start) / step))
    return [(start + i * step, step) for i in range(n)]


class Parsing(unittest.TestCase):
    def test_compact_output(self):
        text = ("stream_index=1|pts_time=10.000000|duration_time=0.032000\n"
                "stream_index=2|pts_time=N/A|duration_time=N/A\n"          # no timestamp: skipped
                "stream_index=1|pts_time=10.032000|duration_time=N/A\n")
        self.assertEqual(parse_packets(text), {1: [(10.0, 0.032), (10.032, None)]})

    def test_file_order_by_position(self):
        """ffprobe hands out a video frame only when the next one starts - after audio
        that lies behind it in the file; the byte position restores the file order."""
        text = ("stream_index=1|pts_time=5.0|duration_time=0.032|pos=2000\n"
                "stream_index=0|pts_time=0.2|duration_time=0.04|pos=564\n"
                "stream_index=1|pts_time=0.3|duration_time=0.032|pos=1000\n")
        self.assertEqual([p[:2] for p in packet_list(text)], [(0, 0.2), (1, 0.3), (1, 5.0)])


class Coverages(unittest.TestCase):
    def test_full_window(self):
        c = coverage(ac3(9.0, 32.0), 10.0, 30.0)
        self.assertAlmostEqual(c.covered, 20.0, places=2)
        self.assertEqual((c.gaps, c.jumps), (0, 0))

    def test_gap(self):
        c = coverage(ac3(10.0, 15.0) + ac3(18.0, 30.0), 10.0, 30.0)
        self.assertAlmostEqual(c.covered, 17.0, delta=0.05)          # whole packets of 32 ms
        self.assertEqual(c.gaps, 1)
        self.assertAlmostEqual(c.longest_gap, 3.0, delta=0.05)

    def test_overlapping_packets_count_once(self):
        c = coverage([(10.0, 1.0), (10.5, 1.0), (10.5, 1.0)], 10.0, 20.0)
        self.assertAlmostEqual(c.covered, 1.5)

    def test_missing_durations_use_the_median(self):
        c = coverage([(10.0, 0.032), (10.032, None), (10.064, 0.032)], 10.0, 20.0)
        self.assertAlmostEqual(c.covered, 0.096)

    def test_backward_jump(self):
        c = coverage(ac3(10.0, 12.0) + ac3(5.0, 7.0), None, None)
        self.assertEqual(c.jumps, 1)

    def test_add(self):
        total = Coverage()
        total.add(Coverage(10.0, 300, 1, 2.0, 0))
        total.add(Coverage(5.0, 150, 0, 0.0, 1))
        self.assertEqual((total.covered, total.packets, total.gaps, total.longest_gap, total.jumps),
                         (15.0, 450, 1, 2.0, 1))


class Windows(unittest.TestCase):
    def test_spread_over_the_parts_and_inside_one_part(self):
        windows = sample_windows([(100.0, 1300.0), (1500.0, 3300.0)])      # 20 + 30 min kept
        self.assertEqual(len(windows), 10)
        for w in windows:
            self.assertEqual(w.length, 20.0)
            inside = [(s, e) for s, e in [(100.0, 1300.0), (1500.0, 3300.0)] if s <= w.source_at and
                      w.source_at + w.length <= e]
            self.assertEqual(len(inside), 1, w)
        first_part = [w for w in windows if w.source_at < 1300]
        self.assertEqual(len(first_part), 4)                               # 1200 s of 3000 s
        w = windows[5]                                                     # in the 2nd part: cut time shifts
        self.assertAlmostEqual(w.cut_at - w.source_at, 1200.0 - 1500.0)

    def test_short_cut_one_window(self):
        self.assertEqual([(w.cut_at, w.source_at, w.length) for w in sample_windows([(10.0, 25.0)])],
                         [(0.0, 10.0, 15.0)])

    def test_nothing_kept(self):
        self.assertEqual(sample_windows([]), [])


class Verdicts(unittest.TestCase):
    W = [Window(0, 0, 20.0), Window(100, 100, 20.0)]

    def test_ok(self):
        self.assertEqual(judge(self.W, {1: Coverage(40.0)}, {1: Coverage(39.9)})[0], OK)

    def test_no_sound_in_the_cut(self):
        self.assertEqual(judge(self.W, {1: Coverage(40.0)}, {})[0], SUSPECT)
        self.assertEqual(judge(self.W, {1: Coverage(40.0)}, {1: Coverage(10.0)})[0], SUSPECT)

    def test_tracks_are_not_paired(self):
        """A PMT change added a track in the cut: the best track counts."""
        source = {1: Coverage(40.0), 2: Coverage(3.0)}                     # audio description: mostly absent
        cut = {1: Coverage(2.0), 3: Coverage(40.0), 4: Coverage(0.0)}
        self.assertEqual(judge(self.W, source, cut)[0], OK)

    def test_recording_without_sound_there(self):
        self.assertEqual(judge(self.W, {1: Coverage(2.0)}, {})[0], INCONCLUSIVE)

    def test_jumping_timestamps(self):
        self.assertEqual(judge(self.W, {1: Coverage(40.0, jumps=1)}, {})[0], INCONCLUSIVE)
        self.assertEqual(judge(self.W, {1: Coverage(40.0)}, {1: Coverage(40.0, jumps=2)})[0], INCONCLUSIVE)

    def test_sound_far_ahead_of_the_picture(self):
        verdict, reason = judge(self.W, {1: Coverage(40.0)}, {1: Coverage(40.0)}, lead=20.1)
        self.assertEqual(verdict, SUSPECT)
        self.assertIn("20.1 s ahead of the picture", reason)
        self.assertEqual(judge(self.W, {1: Coverage(40.0)}, {1: Coverage(40.0)}, lead=0.7)[0], OK)

    def test_undecodable_track_does_not_count(self):
        decoded = [Decoded(1, at, 0.0, -math.inf) for at in (0, 50, 100)]
        self.assertEqual(judge(self.W, {1: Coverage(40.0)}, {1: Coverage(40.0)}, decoded)[0], SUSPECT)
        decoded[0] = Decoded(1, 0, 1.0, -20.0)
        self.assertFalse(plays(1, decoded))                                # 1 of 3 places
        decoded[1] = Decoded(1, 50, 0.9, -20.0)
        self.assertTrue(plays(1, decoded))                                 # 2 of 3 places
        self.assertTrue(plays(2, decoded))                                 # not tested: no objection


class Interleaving(unittest.TestCase):
    def test_lead(self):
        normal = [(0, 0.2, None), (1, 0.21, None), (0, 0.24, None), (1, 0.25, None)]
        self.assertAlmostEqual(audio_lead(normal, 0, {1}), 0.01)
        dumped = [(0, 0.2, None)] + [(1, 0.2 + i * 0.032, None) for i in range(630)] + [(0, 0.24, None)]
        self.assertGreater(audio_lead(dumped, 0, {1}), 20.0)
        self.assertEqual(audio_lead([(1, 5.0, None), (0, 0.2, None)], 0, {1}), 0.0)    # no video before it

    def test_score_of_a_badly_interleaved_cut_is_zero(self):
        check = AudioCheck(SUSPECT, "", cut={1: Coverage(40.0)}, lead=LEAD_LIMIT + 1)
        self.assertEqual(check.score, 0.0)
        check.lead = 0.5
        self.assertEqual(check.score, 40.0)


class Level(unittest.TestCase):
    def test_level(self):
        self.assertEqual(level_db(b""), -math.inf)
        self.assertEqual(level_db(bytes(1000)), -math.inf)                 # digital silence
        full = array("h", [32767, -32767] * 100).tobytes()
        self.assertAlmostEqual(level_db(full), 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
