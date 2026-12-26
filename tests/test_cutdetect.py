import random
import unittest

import helpers  # noqa: F401
from tvcutter import cutdetect as C
from tvcutter.cutdetect import (FIRST_KEPT, LAST_KEPT, CutFinder, CutIndex, ThumbDecoder, _Intervals,
                                choose_cut, cross_scores, frame_distance, is_black, jump_origin)
from tvcutter.seek import KeyframeIndex

N = C.THUMB_W * C.THUMB_H


def scene(seed: int, t: int = 0) -> bytes:
    """A frame of scene *seed* at time *t*: a fixed random texture (each scene
    with its own brightness), slowly getting brighter, plus a little noise."""
    rnd = random.Random(seed)
    level = 40 + (seed * 53) % 160
    base = [max(0, min(255, level + rnd.randint(-40, 40))) for _ in range(N)]
    noise = random.Random(seed * 7919 + t)
    drift = min(t // 10, 30)
    return bytes(max(0, min(255, v + drift + noise.randint(-3, 3))) for v in base)


BLACK = bytes(N)


def raw(frames):
    v = Video([])
    v.frames = frames
    return v


class Video:
    """Frame list built from (kind, length) parts; kind: scene seed, "black", ("fade", seed)."""

    def __init__(self, parts):
        self.frames = []
        for kind, length in parts:
            for t in range(length):
                if kind == "black":
                    self.frames.append(BLACK)
                elif isinstance(kind, tuple) and kind[0] == "fade":
                    level = int(128 * (1 - (t + 1) / (length + 1)))
                    self.frames.append(bytes(int(v * level / 128) for v in scene(kind[1], t)))
                else:
                    self.frames.append(scene(kind, t))
        self.decodes = []

    def decode(self, first, count, cancelled=None):
        self.decodes.append((first, count))
        return self.frames[first:first + count]


class Distances(unittest.TestCase):
    def test_distance(self):
        a, a2, b = scene(1, 0), scene(1, 1), scene(2, 0)
        self.assertEqual(frame_distance(a, a), 0.0)
        self.assertLess(frame_distance(a, a2), 0.1)              # same scene, next frame
        self.assertGreater(frame_distance(a, b), 0.3)            # different scenes

    def test_black(self):
        self.assertTrue(is_black(BLACK))
        self.assertTrue(is_black(bytes([200]) * 10 + bytes(N - 10)))   # a few bright pixels (logo)
        self.assertFalse(is_black(scene(1)))

    def test_cut_flash_and_doubled_frames(self):
        v = Video([(1, 20), (2, 20)]).frames
        s = cross_scores(v, 0, 1, 39)
        self.assertEqual(max(s, key=s.get), 20)
        self.assertTrue(all(x < C.CUT_THRESHOLD for n, x in s.items() if n != 20))
        # a flash frame inside one scene (camera flash, white frame) is not a cut
        v = Video([(1, 10)]).frames + [scene(9)] + Video([(1, 10)]).frames
        self.assertLess(max(cross_scores(v, 0, 1, 20).values()), C.CUT_THRESHOLD)
        # 25p film as 50p: every picture twice - no cut anywhere
        doubled = [f for f in Video([(1, 20)]).frames for _ in range(2)]
        self.assertLess(max(cross_scores(doubled, 0, 1, 39).values()), C.CUT_THRESHOLD)

    def test_audio_gap(self):
        env = [-30.0] * 200
        env[100:105] = [-80.0] * 5
        self.assertAlmostEqual(C.audio_gap(env, 2.0), 50.0)
        self.assertEqual(C.audio_gap(env, 3.5), 0.0)


class IntervalsTest(unittest.TestCase):
    def test_add_merge_gaps(self):
        iv = _Intervals()
        iv.add(10, 20)
        iv.add(30, 40)
        self.assertEqual(iv.gaps(0, 50), [(0, 10), (20, 30), (40, 50)])
        iv.add(20, 30)                                  # touching: merged
        self.assertEqual((iv.lo, iv.hi), ([10], [40]))
        iv.add(5, 12)
        iv.add(38, 45)
        self.assertEqual((iv.lo, iv.hi), ([5], [45]))
        self.assertEqual(iv.run(44), (5, 45))
        self.assertIsNone(iv.run(45))
        self.assertTrue(iv.contains(5))
        self.assertFalse(iv.contains(4))
        self.assertEqual(iv.gaps(10, 20), [])


def index_of(video: Video, fps=25) -> CutIndex:
    idx = CutIndex(fps, len(video.frames) - 1)
    idx.add(0, video.frames, at_end=True)
    return idx


class Index(unittest.TestCase):
    def test_stops_and_next_stop(self):
        v = Video([(1, 30), (2, 30), (3, 30)])
        idx = index_of(v)
        self.assertEqual(idx.stops(1, 89), [30, 60])
        self.assertEqual(idx.next_stop(0, +1, 1000), (30, True))
        self.assertEqual(idx.next_stop(30, +1, 1000), (60, True))     # from the cut frame on
        self.assertEqual(idx.next_stop(60, +1, 1000), (None, True))   # none until the end
        self.assertEqual(idx.next_stop(60, -1, 1000), (30, True))
        self.assertEqual(idx.next_stop(30, -1, 1000), (None, True))
        self.assertEqual(idx.next_stop(0, +1, 20), (None, True))      # beyond the limit

    def test_unknown_parts(self):
        v = Video([(1, 30), (2, 30), (3, 30)])
        idx = CutIndex(25, 89)
        idx.add(0, v.frames[:41])                       # boundaries 1..39 known
        self.assertEqual(idx.next_stop(0, +1, 1000), (30, True))
        self.assertEqual(idx.next_stop(30, +1, 1000), (None, False))  # not scanned yet
        self.assertEqual(idx.frontier(30, +1), 40)
        self.assertEqual(idx.missing(1, 89), [(40, 90)])

    def test_flash_is_one_stop(self):
        v = Video([(1, 30)]).frames + [scene(9)] + Video([(2, 30)]).frames
        idx = index_of(raw(v))
        cands = idx.candidates(1, 60)
        self.assertEqual(sorted(cands), [30, 31])                     # both sides of the flash frame
        self.assertEqual(len(idx.stops(1, 60)), 1)

    def test_black_separator_edges(self):
        v = Video([(1, 30), ("black", 4), (2, 30)])
        idx = index_of(v)
        self.assertEqual(idx.black_edge(30), (30, 34))
        self.assertEqual(idx.black_edge(34), (30, 34))
        self.assertEqual(idx.stops(1, 63), [30, 34])

    def test_fade_to_black_edges(self):
        v = Video([(1, 30), (("fade", 1), 20), ("black", 10), (2, 30)])
        idx = index_of(v)
        cands = idx.candidates(1, 89)
        self.assertTrue(any(48 <= n <= 51 for n in cands), cands)    # end of the fade = black start
        self.assertIn(60, cands)

    def test_long_black_is_content(self):
        v = Video([(1, 30), ("black", 25 * 4), (2, 30)])                # 4 s: a dark scene
        idx = index_of(v)
        self.assertIsNone(idx.black_edge(30))
        self.assertIsNone(idx.black_edge(130))
        self.assertEqual(idx.stops(1, 159), [30, 130])                  # still hard cuts

    def test_black_run_reaching_unscanned_frames_is_open(self):
        v = Video([(1, 30), ("black", 4), (2, 30)])
        idx = CutIndex(25, 63)
        idx.add(0, v.frames[:33])                       # black 30..32 known, 33 not
        self.assertIsNone(idx.black_run(31))
        idx.add(31, v.frames[31:], at_end=True)
        self.assertEqual(idx.black_run(31), (30, 34))


class Choose(unittest.TestCase):
    def test_kind_picks_the_edge_of_a_separator(self):
        idx = index_of(Video([(1, 30), ("black", 4), (2, 30)]))
        cands = idx.candidates(1, 63)
        self.assertEqual(choose_cut(idx, cands, 40, LAST_KEPT).boundary, 30)
        self.assertEqual(choose_cut(idx, cands, 25, FIRST_KEPT).boundary, 34)

    def test_kind_picks_the_edge_of_a_flash(self):
        idx = index_of(raw(Video([(1, 30)]).frames + [scene(9)] + Video([(2, 30)]).frames))
        cands = idx.candidates(1, 60)
        self.assertEqual(choose_cut(idx, cands, 35, LAST_KEPT).boundary, 30)   # flash frame removed
        self.assertEqual(choose_cut(idx, cands, 25, FIRST_KEPT).boundary, 31)  # kept part starts after it

    def test_audio_gap_decides_between_cuts(self):
        idx = index_of(Video([(1, 30), (2, 30), (3, 30)]))
        cands = idx.candidates(1, 89)
        snap = choose_cut(idx, cands, 45, FIRST_KEPT, gaps={60: 40.0})
        self.assertEqual(snap.boundary, 60)
        self.assertEqual(choose_cut(idx, cands, 45, FIRST_KEPT, gaps={30: 40.0}).boundary, 30)
        self.assertIsNone(choose_cut(idx, {}, 45, FIRST_KEPT))

    def test_jump_origin(self):
        self.assertEqual(jump_origin(100, +1, None, 10.0), 100)
        self.assertEqual(jump_origin(97, +1, (100, 9.0), 10.0), 100)     # Kodi landed early
        self.assertEqual(jump_origin(120, -1, (100, 9.0), 10.0), 100)    # played on since the jump
        self.assertEqual(jump_origin(120, -1, (100, 5.0), 10.0), 120)    # long ago: from here


class Finder(unittest.TestCase):
    def video(self):
        # 20 s at 25 fps: cuts at 100, 300 (black 300-303 -> 304), 400 (flash 400 -> 401)
        return Video([(1, 100), (2, 200), ("black", 4), (3, 96)]
                     + [(4, 1)] + [(5, 99)] + [(6, 1)] + [(7, 99)])

    def finder(self, v, **kw):
        kw.setdefault("chunk_seconds", 2.0)
        return CutFinder(25, len(v.frames) - 1, v.decode, **kw)

    def test_refine_from_both_sides(self):
        v = self.video()
        f = self.finder(v)
        for mark in range(80, 121, 5):
            self.assertEqual(f.refine(mark, FIRST_KEPT, 50).boundary, 100, mark)
            self.assertEqual(f.refine(mark, LAST_KEPT, 50).boundary, 100, mark)
        self.assertEqual(f.refine(310, LAST_KEPT, 50).boundary, 300)
        self.assertEqual(f.refine(290, FIRST_KEPT, 50).boundary, 304)
        self.assertIsNone(f.refine(200, FIRST_KEPT, 25))             # nothing within +-1 s

    def test_refine_decodes_only_the_window(self):
        v = self.video()
        f = self.finder(v)
        f.refine(100, FIRST_KEPT, 50)
        decoded = sum(c for _, c in v.decodes)
        self.assertLess(decoded, 130)                                 # +-2 s + margins, not the file

    def test_find_stop_scans_chunk_by_chunk(self):
        v = self.video()
        f = self.finder(v)
        self.assertEqual(f.find_stop(0, +1), 100)
        self.assertEqual(len(v.decodes), 2)                           # 2 s chunks: 0-49, 50-99, ...
        self.assertEqual(f.find_stop(100, +1), 300)
        self.assertEqual(f.find_stop(300, +1), 304)
        self.assertIn(f.find_stop(450, -1), (400, 401))               # the flash frame: one stop
        self.assertEqual(f.find_stop(100, -1), None)                  # start of the recording
        self.assertEqual(f.find_stop(540, +1), None)                  # nothing until the end

    def test_find_stop_cancelled(self):
        v = self.video()
        f = self.finder(v)
        self.assertIsNone(f.find_stop(0, +1, cancelled=lambda: True))

    def test_prefetch_two_cuts_each_way_then_idle(self):
        v = self.video()
        f = self.finder(v, ahead_seconds=30, behind_seconds=30)
        steps = 0
        while f.prefetch_step(200) and steps < 50:
            steps += 1
        idx = f.index
        self.assertGreaterEqual(idx.count_stops(201, idx.frontier(200, +1) - 1), 2)
        self.assertEqual(idx.next_stop(200, -1, 10 ** 6), (100, True))
        self.assertFalse(f.prefetch_step(200))

    def test_prefetch_stops_at_reach(self):
        v = Video([(1, 600)])                                          # 24 s without a cut
        f = CutFinder(25, 599, v.decode, chunk_seconds=2.0, ahead_seconds=5, behind_seconds=2)
        steps = 0
        while f.prefetch_step(250) and steps < 50:
            steps += 1
        self.assertLess(steps, 8)
        self.assertLess(f.index.frontier(250, +1), 250 + 6 * 25 + 50)

    def test_decode_errors_are_skipped(self):
        def broken(first, count, cancelled=None):
            raise RuntimeError("ffmpeg failed")
        f = CutFinder(25, 999, broken, chunk_seconds=2.0)
        self.assertIsNone(f.find_stop(0, +1))                          # ends, no endless retry
        self.assertIsInstance(f.last_error, RuntimeError)

    def test_short_decode_at_the_end(self):
        v = self.video()
        f = CutFinder(25, len(v.frames) + 30, v.decode, chunk_seconds=2.0)   # duration over-estimated
        self.assertIn(f.find_stop(450, +1), (500, 501))                # single frame of scene 6: one stop
        self.assertIsNone(f.find_stop(520, +1))
        self.assertEqual(f.index.last_frame, len(v.frames) - 1)

    def test_audio_is_used_and_errors_ignored(self):
        v = Video([(1, 100), (2, 25), (3, 100)])                       # cuts at 100 and 125
        calls = []

        def audio(start, duration):
            calls.append((start, duration))
            env = [-30.0] * int(duration * 50 + 1)
            k = int(round((125 / 25 - start) * 50))
            env[k - 2:k + 2] = [-90.0] * 4                             # silence at the 2nd cut
            return env
        f = CutFinder(25, 224, v.decode, audio=audio)
        self.assertEqual(f.refine(110, FIRST_KEPT, 50).boundary, 125)
        self.assertTrue(calls)

        def broken(start, duration):
            raise RuntimeError("no audio stream")
        f = CutFinder(25, 224, v.decode, audio=broken)
        self.assertIn(f.refine(110, FIRST_KEPT, 50).boundary, (100, 125))


class Decoder(unittest.TestCase):
    def test_command_is_frame_exact(self):
        kf = KeyframeIndex("rec.ts", video_offset=0.5)
        kf.add([0.0, 10.0, 20.0])
        cmd = ThumbDecoder("ffmpeg", "rec.ts", kf, 25).command(375, 50)   # 15 s
        text = " ".join(cmd)
        self.assertIn("-ss 10.00000", text)                            # 0.5 s before the keyframe + offset
        self.assertIn("trim=start=5.48000", text)                      # 15.5 s - 10 s, minus half a frame
        self.assertIn(f"scale={C.THUMB_W}:{C.THUMB_H}", text)
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "50")
        self.assertEqual(cmd[-3:], ["-f", "rawvideo", "-"])


if __name__ == "__main__":
    unittest.main()
