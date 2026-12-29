"""Smart cut and sound check on recordings generated with ffmpeg (no sample files needed).

The generated recordings have what the samples lack: a second audio track that ends
after 2 s - in the kept part it is an empty stream, like an unused DVB subtitle PID
in a MediaPortal recording - and, for H.264, IDR keyframes (x264, like IDR-only
broadcasters). Once as H.264 (HD), once as MPEG-2 (SD). Skipped without ffmpeg/ffprobe
or without the encoder.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import FFMPEG, FFPROBE, requires_ffmpeg
from test_samples_integration import SAME, ordered_thumbs, sequential_thumbs
from tvcutter.audiocheck import OK, START_PACKETS, SUSPECT, audio_lead, check_audio, packet_list, read_packets
from tvcutter.ffmpeg import build_copy_plan, run_plan
from tvcutter.probe import probe
from tvcutter.repeat import frame_distance
from tvcutter.seek import KeyframeIndex
from tvcutter.smartcut import SmartCutter

FPS = 25


def ffprobe_value(path, entries, stream="v:0"):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", stream, "-show_entries", entries,
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    return out.split()[0].strip(",") if out.split() else ""


def decoded_frames(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_frames",
                          "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout
    return int(out.split()[0].strip(","))


class GeneratedRecording:
    """The tests; the subclasses say how the video is encoded."""
    SIZE = "640x360"
    VIDEO = []

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="tvcutter-generated-")
        cls.src = os.path.join(cls.dir, "recording.ts")
        made = subprocess.run(
            [FFMPEG, "-hide_banner", "-v", "error", "-y",
             "-f", "lavfi", "-i", f"testsrc2=size={cls.SIZE}:rate={FPS},format=yuv420p",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
             "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
             "-t", "16", "-map", "0:v", "-map", "1:a", "-map", "2:a", *cls.VIDEO,
             "-c:a:0", "mp2", "-c:a:1", "ac3", "-output_ts_offset", "10000", "-f", "mpegts", cls.src],
            capture_output=True, text=True)
        if made.returncode != 0:
            shutil.rmtree(cls.dir, ignore_errors=True)
            raise unittest.SkipTest(f"cannot generate the test recording: {made.stderr[-300:]}")
        cls.info = probe(cls.src, FFPROBE)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def cutter(self):
        kf = KeyframeIndex(self.src, FFPROBE, self.info.video_start_time, self.info.video_offset)
        return SmartCutter(self.src, self.info, kf, FFMPEG, FFPROBE, nice=0)

    def smart_cut(self, name, segments):
        out = os.path.join(self.dir, name)
        plans = self.cutter().cut(segments, out)
        return out, plans

    def test_keyframes_are_copied_not_re_encoded(self):
        """H.264: IDR keyframes (POC lsb 0) used to be rejected - every part was re-encoded."""
        part = self.cutter().plan(int(4.3 * FPS), int(13.5 * FPS))
        self.assertIsNotNone(part.middle)
        self.assertLessEqual(part.head[1] - part.head[0], FPS)

    def test_part_with_an_empty_track_is_interleaved(self):
        """The 2nd audio track has no packet in the kept part. Sharing one ffmpeg input
        with the other track it made ffmpeg write all sound before the 2nd video frame."""
        out, plans = self.smart_cut("interleaved.ts", [(4.3, 13.5)])
        a, b = plans[0].a, plans[0].b
        self.assertEqual(decoded_frames(out), b - a)
        self.assertEqual(ffprobe_value(out, "stream=avg_frame_rate"), f"{FPS}/1")   # video parameters found
        cut = probe(out, FFPROBE)
        self.assertEqual([s.codec_name for s in cut.audio_streams], ["mp2", "ac3"])  # same streams as recorded
        start = read_packets(out, FFPROBE, f"%+#{START_PACKETS}", False, nice=0)
        self.assertLess(audio_lead(start, cut.video_index, {s.index for s in cut.audio_streams}), 1.0)

    def test_sound_check(self):
        out, plans = self.smart_cut("checked.ts", [(4.3, 13.5)])
        kept = [(p.a / FPS, p.b / FPS) for p in plans]
        check = check_audio(self.src, self.info, kept, out, FFMPEG, FFPROBE, decode=True, nice=0)
        self.assertEqual(check.verdict, OK, check.lines("test"))
        self.assertTrue(check.decoded)
        mp2 = [d for d in check.decoded if d.stream == 1]
        self.assertTrue(mp2 and all(d.share > 0.5 and d.level > -40 for d in mp2), check.lines("test"))
        silent = os.path.join(self.dir, "silent.ts")
        subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-i", out, "-map", "0:v", "-c", "copy",
                        "-f", "mpegts", silent], check=True)
        check = check_audio(self.src, self.info, kept, silent, FFMPEG, FFPROBE, nice=0)
        self.assertEqual(check.verdict, SUSPECT, check.lines("test"))


def stream_packets(path):
    """codec name -> packet count."""
    out = subprocess.run([FFPROBE, "-v", "error", "-count_packets", "-show_entries", "stream=codec_name,nb_read_packets",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    return {name: int(n) for name, n in (line.strip(",").split(",")[:2] for line in out.split()) if n.isdigit()}


def whole_lead(path, info):
    """How far the sound runs ahead of the picture anywhere in the file."""
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "packet=stream_index,pts_time,duration_time,pos",
                          "-of", "compact=p=0", path], capture_output=True, text=True, check=True).stdout
    return audio_lead(packet_list(out), info.video_index, {s.index for s in info.audio_streams})


class GeneratedMultiPart:
    """Three cut-outs in one recording: before the 1st part, between the parts; the last
    part runs to the end of the file. The 2nd audio track (sound 0..2 s) has packets
    in the 1st part only - every part must still get the same streams for the join."""
    SEGMENTS = [(1.0, 5.3), (7.1, 9.9), (12.3, 16.0)]

    def test_three_parts_frame_exact(self):
        out, plans = self.smart_cut("three.ts", self.SEGMENTS)
        parts = [(p.a, p.b) for p in plans]
        self.assertEqual(len(parts), 3)
        expected = sum(b - a for a, b in parts)
        self.assertEqual(stream_packets(out)[self.CODEC], expected, "frames")
        self.assertEqual(decoded_frames(out), expected, "decodable frames")
        idx, src_idx, pos = [], [], 0
        for a, b in parts:                       # both ends of every part (the joins) and every 10th frame
            for k in sorted(set([0, 1, b - a - 2, b - a - 1] + list(range(0, b - a, 10)))):
                idx.append(pos + k)
                src_idx.append(a + k)
            pos += b - a
        cut, source = ordered_thumbs(out, idx), sequential_thumbs(self.src, src_idx, FPS)
        for i, f in zip(idx, src_idx):
            self.assertIn(i, cut, f"frame {i} missing")
            self.assertLess(frame_distance(cut[i], source[f]), SAME, f"frame {i} of the cut != frame {f}")

    def test_three_parts_streams_and_sound(self):
        out, plans = self.smart_cut("three_sound.ts", self.SEGMENTS)
        info = probe(out, FFPROBE)
        self.assertEqual([s.codec_name for s in info.audio_streams], ["mp2", "ac3"])
        kept = sum(p.b - p.a for p in plans) / FPS
        counts = stream_packets(out)
        self.assertAlmostEqual(counts["mp2"] * 0.024, kept, delta=0.3)            # the 1st track: all parts
        self.assertAlmostEqual(counts["ac3"] * 0.032, 1.0, delta=0.15)            # the 2nd: 1.0..2.0 s of part 1
        self.assertLess(whole_lead(out, info), 1.0)
        check = check_audio(self.src, self.info, [(p.a / FPS, p.b / FPS) for p in plans], out, FFMPEG, FFPROBE,
                            decode=True, nice=0)
        self.assertEqual(check.verdict, OK, check.lines("test"))

    def test_three_parts_keyframe_cut_sound_check(self):
        """The windows of the check follow the parts also when keyframe-cut parts end a
        few frames late."""
        out = os.path.join(self.dir, "three_keyframe.ts")
        kf = KeyframeIndex(self.src, FFPROBE, self.info.video_start_time, self.info.video_offset)
        plan = build_copy_plan(self.src, self.SEGMENTS, out, ffmpeg=FFMPEG, offset=self.info.video_offset,
                               keyframes=kf)
        run_plan(plan, nice=0)
        check = check_audio(self.src, self.info, plan.segments, out, FFMPEG, FFPROBE, decode=True, nice=0)
        self.assertEqual(check.verdict, OK, check.lines("test"))
        # The ended 2nd track left no stray packets that moved a part: 16.3 s for 9.2 s kept
        # before; now 10.7 s like without that track (keyframe-cut ends run a few frames
        # long and the joins leave small gaps).
        kept = sum(e - s for s, e in plan.segments)
        self.assertLess(float(ffprobe_value(out, "stream=duration")), kept + 2.0)


@requires_ffmpeg
class GeneratedH264(GeneratedRecording, GeneratedMultiPart, unittest.TestCase):
    CODEC = "h264"
    VIDEO = ["-c:v", "libx264", "-preset", "ultrafast", "-x264-params", f"keyint={FPS}:min-keyint={FPS}:bframes=2"]


@requires_ffmpeg
class GeneratedMpeg2(GeneratedRecording, GeneratedMultiPart, unittest.TestCase):
    CODEC = "mpeg2video"
    SIZE = "720x576"
    VIDEO = ["-c:v", "mpeg2video", "-b:v", "4M", "-g", "12", "-bf", "2"]


if __name__ == "__main__":
    unittest.main()
