"""End-to-end tests on the real recordings in $TVCUTTER_SAMPLES.

Skipped automatically when ffmpeg/ffprobe or the sample files are missing.
Frame identity is checked on 32x18 greyscale thumbnails (mean abs. difference).
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers
from helpers import FFMPEG, FFPROBE, requires_ffmpeg
from tvcutter.cutlist import Cut, CutList
from tvcutter.ffmpeg import build_copy_plan, run_plan
from tvcutter.probe import probe
from tvcutter.repeat import THUMB_H, THUMB_W, detect_repeat, frame_distance, gray_thumbs
from tvcutter.seek import KeyframeIndex
from tvcutter.smartcut import SmartCutter
from tvcutter.repeat import audio_envelope, correlate
from tvcutter.timecode import format_timecode, frame_to_seconds

SAME = 3.0        # max mean abs. difference for "identical frame" (decoder/scaler noise)
COPY_END_TOLERANCE = 0.25  # seconds of overshoot allowed at the end of a stream-copied part
DIFFERENT = 20.0  # min difference across a hard scene change


def _video_start(path: str) -> float:
    """Absolute timestamp of the first video frame (with -copyts, filters see absolute t)."""
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=start_time",
                          "-select_streams", "v:0", "-of", "json", path], capture_output=True, check=True).stdout
    return float(json.loads(out)["streams"][0]["start_time"])


def decode_order_thumbs(path: str, frames: list[int]) -> dict[int, bytes]:
    """Frames by position in the decoder output (copy-mode tests: the extra frames at
    a join are counted as they are shown)."""
    expr = "+".join(f"eq(n\\,{f})" for f in sorted(set(frames)))
    raw = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-i", path, "-map", "0:v:0",
                          "-vf", f"select='{expr}',scale={THUMB_W}:{THUMB_H},format=gray",
                          "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    size = THUMB_W * THUMB_H
    return {f: raw[i * size:(i + 1) * size] for i, f in enumerate(sorted(set(frames)))}


def ordered_thumbs(path: str, frames: list[int]) -> dict[int, bytes]:
    """Frames of a cut result by position: frame i = the packet with the i-th smallest
    timestamp. Selected by exact timestamp, so undecodable frames (copied from a
    damaged source) are simply absent instead of shifting all following frames."""
    pk = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts",
                         "-of", "csv=p=0", path], capture_output=True, check=True, text=True).stdout.split()
    pts = sorted(int(x.strip(",")) for x in pk if x.strip(",").isdigit())
    wanted = {pts[f]: f for f in sorted(set(frames)) if f < len(pts)}
    expr = "+".join(f"eq(round(t*90000)\\,{p})" for p in sorted(wanted))
    out = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "info", "-copyts", "-i", path, "-map", "0:v:0",
                          "-vf", f"select='{expr}',showinfo,scale={THUMB_W}:{THUMB_H},format=gray",
                          "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                         capture_output=True, check=True)
    import re as _re
    got_pts = [int(m) for m in _re.findall(r"pts: *(\d+)", out.stderr.decode("utf-8", "replace"))]
    size = THUMB_W * THUMB_H
    return {wanted[p]: out.stdout[i * size:(i + 1) * size] for i, p in enumerate(got_pts) if p in wanted}


def sequential_thumbs(src: str, frames: list[int], fps: float | None = None) -> dict[int, bytes]:
    """Reference: decode from the file start without seeking and pick frames by
    *timestamp* (frame index = (pts - first video pts) * fps). Selecting by decode
    order would be wrong whenever a decoder drops frames (e.g. at the start of a
    recording)."""
    if fps is None:
        fps = float(probe(src, FFPROBE).fps)
    t0 = _video_start(src)
    wanted = sorted(set(frames))
    expr = "+".join(f"eq(round((t-{t0:.5f})*{fps:g})\\,{f})" for f in wanted)
    raw = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-copyts", "-i", src, "-map", "0:v:0",
                          "-vf", f"select='{expr}',scale={THUMB_W}:{THUMB_H},format=gray",
                          "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    size = THUMB_W * THUMB_H
    got = [raw[i * size:(i + 1) * size] for i in range(len(raw) // size)]
    if len(got) != len(wanted):  # some frames are not decodable (damaged start of a recording)
        return ordered_thumbs_by_index(src, wanted, fps)
    return dict(zip(wanted, got))


def ordered_thumbs_by_index(src: str, frames: list[int], fps: float) -> dict[int, bytes]:
    """Like sequential_thumbs, but tolerates undecodable frames (absent in the result)."""
    t0 = _video_start(src)
    out = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "info", "-copyts", "-i", src, "-map", "0:v:0",
                          "-vf", "select='" + "+".join(f"eq(round((t-{t0:.5f})*{fps:g})\\,{f})" for f in frames)
                          + f"',showinfo,scale={THUMB_W}:{THUMB_H},format=gray",
                          "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True, check=True)
    import re as _re
    times = [float(m) for m in _re.findall(r"pts_time:([0-9.]+)", out.stderr.decode("utf-8", "replace"))]
    size = THUMB_W * THUMB_H
    return {int(round((t - t0) * fps)): out.stdout[i * size:(i + 1) * size] for i, t in enumerate(times)}


@requires_ffmpeg
class Samples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = helpers.available_samples()
        if not cls.samples:
            raise unittest.SkipTest(f"no sample recordings in {helpers.SAMPLES}")
        cls.truth = helpers.load_ground_truth()
        cls.info = {p: probe(str(p), FFPROBE) for p in cls.samples}

    def kf(self, path):
        info = self.info[path]
        return KeyframeIndex(str(path), FFPROBE, info.video_start_time, info.video_offset)

    def cuts(self, path):
        return helpers.truth_cuts(self.truth[path.name], self.info[path].fps)

    def test_probe(self):
        for path in self.samples:
            with self.subTest(path.name):
                info = self.info[path]
                self.assertEqual(info.fps, self.truth[path.name]["fps"])
                self.assertGreater(info.duration, 60)

    def test_exact_seek_matches_sequential_decode(self):
        """The core of frame-accurate editing: seeking must hit exactly the requested frame."""
        for path in self.samples:
            info = self.info[path]
            kf = self.kf(path)
            wanted = set()
            for c in self.cuts(path):
                for f in (c.last_kept, c.first_kept, c.ad_end):
                    if f is not None:
                        wanted |= {f - 1, f, f + 1}
            ref = sequential_thumbs(str(path), sorted(wanted))
            for f in sorted(wanted):
                with self.subTest(path.name, frame=format_timecode(f, info.fps)):
                    got = gray_thumbs(FFMPEG, str(path), kf, info.fps, f, 1)[0]
                    self.assertLess(frame_distance(got, ref[f]), SAME)

    def test_marks_are_on_transitions(self):
        """last_kept -> next frame and previous frame -> first_kept are hard changes
        (except in the dark fade of 'Dame' and the repeat case)."""
        checks = {"Ice Age": [("last_kept", +1), ("first_kept", -1)],
                  "Cinderella": [("last_kept", +1), ("ad_end", -1)]}
        for path in self.samples:
            key = next((k for k in checks if path.name.startswith(k)), None)
            if not key:
                continue
            info, kf = self.info[path], self.kf(path)
            for c in self.cuts(path):
                for field, step in checks[key]:
                    f = getattr(c, field)
                    a, b = gray_thumbs(FFMPEG, str(path), kf, info.fps, min(f, f + step), 2)
                    with self.subTest(path.name, field=field):
                        self.assertGreater(frame_distance(a, b), DIFFERENT)

    def test_repeat_case_first_kept_equals_last_kept(self):
        for path in self.samples:
            info, kf = self.info[path], self.kf(path)
            for c in self.cuts(path):
                if c.first_new is None:
                    continue
                last = gray_thumbs(FFMPEG, str(path), kf, info.fps, c.last_kept, 1)[0]
                dup, new = gray_thumbs(FFMPEG, str(path), kf, info.fps, c.first_kept, 2)
                self.assertLess(frame_distance(last, dup), SAME)
                self.assertGreater(frame_distance(last, new), DIFFERENT)

    def test_repeat_detection(self):
        """User marks last kept frame and the end of the ads; detection proposes the
        first new frame after the repeat."""
        for path in self.samples:
            info, kf = self.info[path], self.kf(path)
            for c in self.cuts(path):
                if c.ad_end is None:
                    continue
                with self.subTest(path.name):
                    result = detect_repeat(FFMPEG, str(path), info.fps, kf,
                                           frame_to_seconds(c.start, info.fps),
                                           frame_to_seconds(c.ad_end, info.fps),
                                           search_seconds=min(180, info.duration - c.ad_end / info.fps))
                    self.assertIsNotNone(result, "no repeat found")
                    self.assertEqual(format_timecode(result.new_end_frame, info.fps),
                                     format_timecode(c.first_new, info.fps))

    def test_no_repeat_detected_without_repeat(self):
        for path in self.samples:
            if not path.name.startswith("Ice Age"):
                continue
            info, kf = self.info[path], self.kf(path)
            c = self.cuts(path)[0]
            result = detect_repeat(FFMPEG, str(path), info.fps, kf,
                                   frame_to_seconds(c.start, info.fps),
                                   frame_to_seconds(c.first_kept, info.fps), search_seconds=60)
            self.assertIsNone(result)

    def test_copy_cut_joins_at_expected_frames(self):
        """Stream copy: every kept part starts exactly at its (keyframe-snapped) first
        frame; it ends at the intended last frame plus a few extra frames at most
        (B-frame reordering, COPY_END_TOLERANCE). Exact ends need smart cut.
        Picture identity is checked on Cinderella and Ice Age (Dame is a dark fade)."""
        for path in self.samples:
            info, kf = self.info[path], self.kf(path)
            cuts = [Cut(frame_to_seconds(c.start, info.fps), frame_to_seconds(c.end, info.fps))
                    for c in self.cuts(path)]
            segments = CutList(cuts).keep_segments(info.duration)
            tol = int(COPY_END_TOLERANCE * info.fps)
            with self.subTest(path.name), tempfile.TemporaryDirectory() as d:
                out = str(Path(d) / "out.ts")
                plan = build_copy_plan(str(path), segments, out, work_dir=d, ffmpeg=FFMPEG,
                                       offset=info.video_offset, keyframes=kf)
                run_plan(plan)
                result = probe(out, FFPROBE)
                self.assertEqual(len(result.audio_streams), len(info.audio_streams))
                count = lambda f: int(subprocess.run(  # noqa: E731  decodable video frames
                    [FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_frames",
                     "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", f],
                    capture_output=True, text=True, check=True).stdout.split()[0].strip(","))
                # container duration (audio) can exceed the last video frame: cap at real count
                src_frames = count(str(path))
                parts = [(round(s * info.fps), min(src_frames, round(e * info.fps))) for s, e in plan.segments]
                kept = sum(e - s for s, e in parts)
                frames = count(out)
                self.assertTrue(kept <= frames <= kept + tol * len(parts),
                                f"{frames} frames, expected {kept}..{kept + tol * len(parts)}")
                if path.name.startswith("Dame"):
                    continue
                # walk the junctions: out frame pos+n-1 == src last frame of the part, and the
                # next part's first source frame follows within `tol` extra frames
                pos = 0
                for i, (a, b) in enumerate(parts):
                    n = b - a
                    idx = list(range(pos, pos + 2)) + list(range(pos + n - 1, min(frames, pos + n + tol + 1)))
                    o = decode_order_thumbs(out, idx)
                    src_ids = [a, a + 1, b - 1] + ([parts[i + 1][0]] if i + 1 < len(parts) else [])
                    ref = sequential_thumbs(str(path), src_ids)
                    self.assertLess(frame_distance(o[pos], ref[a]), SAME, f"start {format_timecode(a, info.fps)}")
                    self.assertLess(frame_distance(o[pos + 1], ref[a + 1]), SAME)
                    self.assertLess(frame_distance(o[pos + n - 1], ref[b - 1]), SAME,
                                    f"end {format_timecode(b - 1, info.fps)}")
                    if i + 1 == len(parts):
                        break
                    nxt = parts[i + 1][0]
                    extra = next((x for x in range(tol + 1) if pos + n + x in o
                                  and frame_distance(o[pos + n + x], ref[nxt]) < SAME), None)
                    self.assertIsNotNone(extra, f"next part not found within {tol} frames after "
                                                f"{format_timecode(b - 1, info.fps)}")
                    pos += n + extra

    # ------------------------------------------------------------------ smart cut
    SMART_CASES = {
        "Ice Age": [[(0, 1469), (7301, 8969)],                       # reference cut
                    [(100, 1469), (2580, 5003), (7310, 8969)],       # mid-GOP, interlaced
                    [(3, 40), (50, 60)]],                            # parts shorter than a GOP
        "Cinderella": [[(0, 3256), (10385, 13598)],
                       [(17, 3250), (10390, 11000), (12001, 13598)]],
        "Dame": [[(1775, 3000), (3333, 5555), (6001, 7735)],          # H.264, open GOP joins
                 [(0, 1000), (1005, 1010), (4000, 7735)]],            # damaged recording start
    }

    def test_smart_cut_cancel_stops_ffmpeg_and_leaves_nothing(self):
        """Cancel during a running ffmpeg step: Cancelled at once, no output, no temp folder."""
        import time
        from tvcutter.ffmpeg import Cancelled
        path = self.samples[0]
        info, kf = self.info[path], self.kf(path)
        with tempfile.TemporaryDirectory() as d:
            out = str(Path(d) / "out.ts")
            calls = []

            def cancel():                       # checked while ffmpeg runs and between steps
                calls.append(time.monotonic())
                return len(calls) >= 2

            sc = SmartCutter(str(path), info, kf, FFMPEG, FFPROBE, nice=0)
            with self.assertRaises(Cancelled):
                sc.cut([(1.3, info.duration - 1.3)], out, should_cancel=cancel)
            self.assertEqual(os.listdir(d), [])

    def test_smart_cut_frame_exact(self):
        """Every kept frame is in the output, decodable, at the right position."""
        for path in self.samples:
            key = next((k for k in self.SMART_CASES if path.name.startswith(k)), None)
            if key is None:
                continue
            info, kf = self.info[path], self.kf(path)
            fps = float(info.fps)
            src_bad = None
            for parts in self.SMART_CASES[key]:
                with self.subTest(path.name, parts=parts), tempfile.TemporaryDirectory() as d:
                    out = str(Path(d) / "out.ts")
                    sc = SmartCutter(str(path), info, kf, FFMPEG, FFPROBE, nice=0)
                    plans = sc.cut([(a / fps, b / fps) for a, b in parts], out)
                    parts = [(p.a, p.b) for p in plans]
                    expected = sum(b - a for a, b in parts)
                    pk = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_frames",
                                         "-count_packets", "-show_entries", "stream=nb_read_frames,nb_read_packets",
                                         "-of", "csv=p=0", out], capture_output=True, text=True, check=True)
                    decoded, packets = (int(x) for x in pk.stdout.split()[0].strip(",").split(","))
                    self.assertEqual(packets, expected, "frame count")
                    if src_bad is None:  # frames the source itself cannot decode (damaged start)
                        src_bad = self._undecodable(str(path))
                    inherited = sum(1 for a, b in parts for f in src_bad if a <= f < b)
                    self.assertEqual(decoded, expected - inherited, "decodable frames")
                    idx, src_idx, pos = [], [], 0
                    for a, b in parts:
                        for k in sorted(set([0, 1, b - a - 2, b - a - 1] + list(range(0, b - a, 25)))):
                            if 0 <= k < b - a:
                                idx.append(pos + k)
                                src_idx.append(a + k)
                        pos += b - a
                    fr = subprocess.run([FFPROBE, "-v", "quiet", "-select_streams", "v:0", "-show_entries",
                                         "frame=pts", "-of", "csv=p=0", out], capture_output=True, text=True).stdout.split()
                    F = [int(x.strip(",")) for x in fr if x.strip(",").lstrip("-").isdigit()]
                    self.assertEqual(sum(1 for x, y in zip(F, F[1:]) if y <= x), 0, "decoder output order")
                    O = ordered_thumbs(out, idx)
                    S = sequential_thumbs(str(path), src_idx, fps)
                    for i, f in zip(idx, src_idx):
                        if f in src_bad:
                            continue
                        self.assertTrue(i in O, f"output frame {i} (source {f}) missing")
                        self.assertLess(frame_distance(O[i], S[f]), SAME,
                                        f"output frame {i} != source frame {format_timecode(f, info.fps)}")
                    if len(parts) > 1 and info.audio_streams:
                        self._check_av_sync(out, str(path), info, parts)

    def _undecodable(self, src):
        pk = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts",
                             "-of", "csv=p=0", src], capture_output=True, text=True, check=True).stdout.split()
        fr = subprocess.run([FFPROBE, "-v", "quiet", "-select_streams", "v:0", "-show_entries", "frame=pts",
                             "-of", "csv=p=0", src], capture_output=True, text=True, check=True).stdout.split()
        P = sorted(int(x.strip(",")) for x in pk if x.strip(",").isdigit())
        F = {int(x.strip(",")) for x in fr if x.strip(",").isdigit()}
        return {i for i, p in enumerate(P) if p not in F}

    def _check_av_sync(self, out, src, info, parts):
        """Audio after the last join lines up with the picture (within 40 ms)."""
        o_info = probe(out, FFPROBE)
        okf = KeyframeIndex(out, FFPROBE, o_info.video_start_time, o_info.video_offset)
        skf = self.kf(Path(src))
        fps = float(info.fps)
        a, b = parts[-1]
        if (b - a) / fps < 8:
            return
        pk = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts",
                             "-of", "csv=p=0", out], capture_output=True, text=True, check=True).stdout.split()
        pts = sorted(int(x.strip(",")) for x in pk if x.strip(",").isdigit())
        join = (pts[sum(q - p for p, q in parts[:-1])] - pts[0]) / 90000   # output time of frame a
        ref = audio_envelope(FFMPEG, src, skf, a / fps + 1.0, 4.0)
        got = audio_envelope(FFMPEG, out, okf, join, 6.0)
        scores = correlate(ref, got)
        lag = (max(range(len(scores)), key=scores.__getitem__) - 50) / 50    # 50 Hz envelope
        self.assertLessEqual(abs(lag), 0.04, f"audio offset {lag * 1000:.0f} ms after the join")


if __name__ == "__main__":
    unittest.main()
