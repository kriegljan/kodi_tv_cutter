import os
import sys
import tempfile
import time
import unittest
from fractions import Fraction

import helpers  # noqa: F401
from tvcutter.probe import parse_ffprobe_json, parse_keyframe_csv, summarize
from tvcutter.ffmpeg import Cancelled, build_copy_plan, concat_escape, condense, run_low_priority
from tvcutter.seek import KeyframeIndex

# Shape of real `ffprobe -of json -show_format -show_streams` output for a DVB-T2 HD recording
FFPROBE_HD = {
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1280, "height": 720,
         "r_frame_rate": "50/1", "avg_frame_rate": "50/1", "field_order": "progressive"},
        {"index": 1, "codec_type": "audio", "codec_name": "mp2", "channels": 2,
         "tags": {"language": "deu"}},
        {"index": 2, "codec_type": "audio", "codec_name": "ac3", "channels": 6,
         "tags": {"language": "deu"}},
        {"index": 3, "codec_type": "subtitle", "codec_name": "dvb_teletext"},
    ],
    "format": {"start_time": "41234.567800", "duration": "5400.120000"},
}


class ProbeParsing(unittest.TestCase):
    def test_hd(self):
        info = parse_ffprobe_json("x.ts", FFPROBE_HD)
        self.assertEqual(info.fps, 50)
        self.assertEqual((info.width, info.height, info.video_codec), (1280, 720, "h264"))
        self.assertAlmostEqual(info.start_time, 41234.5678)
        self.assertEqual(len(info.audio_streams), 2)
        self.assertEqual(info.video_offset, 0.0)

    def test_video_offset(self):
        data = {"streams": [{"index": 0, "codec_type": "video", "codec_name": "mpeg2video",
                             "avg_frame_rate": "25/1", "start_time": "0.152"}],
                "format": {"duration": "10", "start_time": "0.100"}}
        self.assertAlmostEqual(parse_ffprobe_json("x", data).video_offset, 0.052)

    def test_interlaced_field_rate_prefers_avg(self):
        data = {"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264",
                             "r_frame_rate": "50/1", "avg_frame_rate": "25/1"}],
                "format": {"duration": "10"}}
        self.assertEqual(parse_ffprobe_json("x", data).fps, 25)

    def test_fallback_to_r_frame_rate(self):
        data = {"streams": [{"index": 0, "codec_type": "video", "codec_name": "mpeg2video",
                             "r_frame_rate": "25/1", "avg_frame_rate": "0/0"}],
                "format": {"duration": "10"}}
        self.assertEqual(parse_ffprobe_json("x", data).fps, Fraction(25))

    def test_no_video(self):
        with self.assertRaises(ValueError):
            parse_ffprobe_json("x", {"streams": [{"index": 0, "codec_type": "audio"}]})

    def test_unknown_frame_rate_allowed_on_request(self):
        data = {"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264",
                             "r_frame_rate": "90000/1", "avg_frame_rate": "0/0"}],
                "format": {"duration": "10"}}
        with self.assertRaises(ValueError):
            parse_ffprobe_json("x", data)
        self.assertEqual(parse_ffprobe_json("x", data, require_fps=False).fps, 0)

    def test_summary_for_the_log(self):
        """PIDs, programs, codecs, layout, language, dispositions: what tells a recording apart."""
        data = {"streams": [
                    {"index": 0, "id": "0x30", "codec_type": "video", "codec_name": "h264", "profile": "High",
                     "width": 1280, "height": 720, "field_order": "progressive", "avg_frame_rate": "50/1",
                     "level": 40, "pix_fmt": "yuv420p", "has_b_frames": 2, "start_time": "0.630322",
                     "time_base": "1/90000"},
                    {"index": 1, "id": "0x40", "codec_type": "audio", "codec_name": "ac3", "sample_rate": "48000",
                     "channels": 6, "channel_layout": "5.1(side)", "bit_rate": "448000",
                     "tags": {"language": "deu"}, "disposition": {"default": 0, "visual_impaired": 1}},
                    {"index": 2, "id": "0x50", "codec_type": "subtitle", "codec_name": "dvb_subtitle",
                     "start_time": "N/A"}],
                "programs": [{"program_id": 137, "pmt_pid": 32, "pcr_pid": 48, "nb_streams": 3}],
                "format": {"format_name": "mpegts", "start_time": "0.050489", "duration": "124.82",
                           "size": "144349220", "bit_rate": "9251000", "nb_streams": 3, "nb_programs": 1}}
        lines = summarize(data)
        self.assertEqual(lines[0], "format mpegts: start 0.050 s, duration 124.820 s, 144.3 MB, 9.25 Mbit/s, "
                                   "3 streams, 1 programs")
        self.assertEqual(lines[1], "program 137 (0x89): PMT 0x20, PCR 0x30, 3 streams")
        self.assertEqual(lines[2], "#0 0x30 video h264 High 1280x720 progressive 50/1 fps level 40 yuv420p "
                                   "b-frames 2 start 0.630 duration ? tb 1/90000")
        self.assertEqual(lines[3], "#1 0x40 audio ac3 48000 Hz 6 ch 5.1(side) 448000 bit/s deu [visual_impaired] "
                                   "start ? duration ? tb ?")
        self.assertEqual(lines[4], "#2 0x50 subtitle dvb_subtitle start ? duration ? tb ?")
        self.assertEqual(parse_ffprobe_json("x", data).summary, lines)

    def test_keyframe_csv(self):
        csv = "100.00,K__\n100.04,___\n100.52,K_\nN/A,K\n"
        result = parse_keyframe_csv(csv, start_time=100.0)
        self.assertEqual(len(result), 2)
        for got, want in zip(result, [0.0, 0.52]):
            self.assertAlmostEqual(got, want)


class CopyPlanOffset(unittest.TestCase):
    def test_offset_added_to_seek(self):
        with tempfile.TemporaryDirectory() as d:
            plan = build_copy_plan("/in.ts", [(10.0, 20.0)], os.path.join(d, "o.ts"),
                                   work_dir=d, offset=0.048)
            argv = plan.steps[0].argv
            self.assertEqual(argv[argv.index("-ss") + 1], "10.048")


class CopyPlanKeyframes(unittest.TestCase):
    def test_snap_and_exact_seek(self):
        kf = KeyframeIndex("/in.ts")
        kf.add([0.0, 290.5, 292.4, 293.8, 400.0])
        with tempfile.TemporaryDirectory() as d:
            plan = build_copy_plan("/in.ts", [(0, 58.72), (292.04, 5400), (395.0, 399.0)],
                                   os.path.join(d, "o.ts"), work_dir=d, offset=0.05, keyframes=kf)
            # third segment contains no keyframe -> dropped; second starts at keyframe 292.4
            self.assertEqual(plan.segments, [(0, 58.72), (292.4, 5400)])
            argv = plan.steps[1].argv
            self.assertEqual(argv.count("-ss"), 1)
            # input seek to the midpoint between previous keyframe (290.5) and 292.4, + offset
            self.assertEqual(argv[argv.index("-ss") + 1], f"{(290.5 + 292.4) / 2 + 0.05:.3f}")
            self.assertLess(argv.index("-ss"), argv.index("-i"))
            # -t counts from the requested point
            self.assertEqual(argv[argv.index("-t") + 1], f"{5400 - (290.5 + 292.4) / 2 - 0.004:.3f}")

class CopyPlan(unittest.TestCase):
    SRC = "/rec/Ice Age - Kollision voraus!-kabel eins2025-06-1720-14.ts"

    def test_plan_structure(self):
        with tempfile.TemporaryDirectory() as d:
            plan = build_copy_plan(self.SRC, [(0, 58.72), (292.04, 5400)],
                                   os.path.join(d, "out.ts"), work_dir=d, ffmpeg="ffmpeg")
            self.assertEqual(len(plan.steps), 3)
            seg0 = plan.steps[0].argv
            # file name with spaces and '!' is passed as a single argv element
            self.assertIn(self.SRC, seg0)
            self.assertNotIn("-ss", seg0)          # segment from the start: no seek
            self.assertEqual(seg0[seg0.index("-t") + 1], "58.716")
            seg1 = plan.steps[1].argv
            self.assertEqual(seg1[seg1.index("-ss") + 1], "292.040")  # without keyframe index: plain seek
            # -ss must precede -i (fast input seeking)
            self.assertLess(seg1.index("-ss"), seg1.index("-i"))
            self.assertEqual(plan.steps[-1].argv[-1], os.path.join(d, "out.ts"))
            self.assertEqual(plan.concat_list.count("file '"), 2)
            self.assertAlmostEqual(plan.total_duration, 2 * (58.72 + 5400 - 292.04))

    def test_refuses_overwrite_of_source(self):
        with self.assertRaises(ValueError):
            build_copy_plan(self.SRC, [(0, 10)], self.SRC)

    def test_refuses_empty(self):
        with self.assertRaises(ValueError):
            build_copy_plan(self.SRC, [], "/tmp/out.ts")

    def test_concat_escape(self):
        self.assertEqual(concat_escape("/a/it's.ts"), "'/a/it'\\''s.ts'")


class GroundTruthFile(unittest.TestCase):
    def test_parses(self):
        truth = helpers.load_ground_truth()
        self.assertEqual(len(truth), 3)
        for name, entry in truth.items():
            for cut in helpers.truth_cuts(entry):
                self.assertLess(cut.start, cut.end, name)
                if cut.ad_end is not None:
                    self.assertTrue(cut.start < cut.ad_end < cut.end, name)


class CancelRunning(unittest.TestCase):
    """Cancel stops a running ffmpeg right away (a stream copy of a long part takes minutes)."""

    def test_killed_within_a_moment(self):
        start = time.monotonic()
        with self.assertRaises(Cancelled):
            run_low_priority([sys.executable, "-c", "import time; time.sleep(30)"], nice=0,
                             should_cancel=lambda: time.monotonic() - start > 0.5)
        self.assertLess(time.monotonic() - start, 3)

    def test_output_and_errors_as_without_cancel(self):
        self.assertEqual(run_low_priority([sys.executable, "-c", "print('hi')"], nice=0,
                                          should_cancel=lambda: False).strip(), b"hi")
        with self.assertRaises(RuntimeError) as cm:
            run_low_priority([sys.executable, "-c", "import sys; sys.exit('broken')"], nice=0,
                             should_cancel=lambda: False)
        self.assertIn("broken", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class FfmpegMessages(unittest.TestCase):
    def test_condense_groups_by_kind(self):
        text = ("[mpegts @ 0x55aa] Packet corrupt (stream = 1, dts = 123)\n"
                "[mpegts @ 0x66bb] Packet corrupt (stream = 1, dts = 456)\n\n"
                "New audio stream 0:4 at pos:12345 and DTS:12.5s\n")
        self.assertEqual(condense(text), ["2x [mpegts @ 0x55aa] Packet corrupt (stream = 1, dts = 123)",
                                          "New audio stream 0:4 at pos:12345 and DTS:12.5s"])

    def test_condense_limits_the_kinds(self):
        text = "\n".join(f"message kind {chr(65 + i)}" for i in range(20))
        lines = condense(text, limit=5)
        self.assertEqual(len(lines), 6)
        self.assertEqual(lines[-1], "... and 15 more kinds of messages")

    def test_warnings_of_a_successful_run_are_reported(self):
        seen = []
        run_low_priority([sys.executable, "-c", "import sys; sys.stderr.write('careful\\n')"], nice=0,
                         on_stderr=seen.append)
        self.assertEqual(seen, ["careful\n"])
        run_low_priority([sys.executable, "-c", "pass"], nice=0, on_stderr=seen.append)
        self.assertEqual(len(seen), 1)                     # nothing said: no call
