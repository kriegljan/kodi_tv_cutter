import unittest
from fractions import Fraction

import helpers  # noqa: F401  (sets sys.path)
from tvcutter.timecode import (parse_timecode, format_timecode, frame_to_seconds,
                               seconds_to_frame)


class ParseTimecode(unittest.TestCase):
    def test_minutes_seconds_frames(self):
        self.assertEqual(parse_timecode("2:10.05", 25), (2 * 60 + 10) * 25 + 5)
        self.assertEqual(parse_timecode("00:58.18", 25), 58 * 25 + 18)

    def test_hours(self):
        self.assertEqual(parse_timecode("01:02:03.04", 25), 3723 * 25 + 4)

    def test_frame_is_not_a_decimal_fraction(self):
        # ".5" means frame 5, not half a second
        self.assertEqual(parse_timecode("00:01.5", 25), 25 + 5)

    def test_colon_alias_from_notes(self):
        # "ad finished at 05:34:20" == 05:34.20
        self.assertEqual(parse_timecode("05:34:20", 25), parse_timecode("05:34.20", 25))

    def test_50fps(self):
        self.assertEqual(parse_timecode("00:35.25", 50), 35 * 50 + 25)

    def test_frame_out_of_range(self):
        with self.assertRaises(ValueError):
            parse_timecode("00:35.25", 25)

    def test_garbage(self):
        for bad in ("", "abc", "1.2.3", "00:61.00"):
            with self.assertRaises(ValueError, msg=bad):
                parse_timecode(bad, 25)


class FormatTimecode(unittest.TestCase):
    def test_roundtrip(self):
        for fps in (25, 50, Fraction(30000, 1001)):
            for frame in (0, 1, 24, 25, 3254, 99999):
                with self.subTest(fps=fps, frame=frame):
                    self.assertEqual(parse_timecode(format_timecode(frame, fps), fps), frame)

    def test_format(self):
        self.assertEqual(format_timecode(3255, 25), "00:02:10.05")


class Seconds(unittest.TestCase):
    def test_conversion(self):
        self.assertAlmostEqual(frame_to_seconds(3255, 25), 130.2)
        self.assertEqual(seconds_to_frame(130.2, 25), 3255)
        self.assertEqual(seconds_to_frame(130.21, 25), 3255)


if __name__ == "__main__":
    unittest.main()
