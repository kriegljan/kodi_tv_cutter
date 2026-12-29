import unittest

import helpers  # noqa: F401
from tvcutter.cutlist import Cut, CutList, normalize


class CutListEditing(unittest.TestCase):
    def test_mark_pairs(self):
        cl = CutList()
        self.assertEqual(cl.mark(130.2), "start")
        self.assertEqual(cl.mark(415.36), "end")
        self.assertEqual(cl.cuts, [Cut(130.2, 415.36)])
        self.assertIsNone(cl.pending_start)

    def test_mark_reversed_order_is_sorted(self):
        cl = CutList()
        cl.mark(500)
        cl.mark(100)
        self.assertEqual(cl.cuts, [Cut(100, 500)])

    def test_zero_length_mark_ignored(self):
        cl = CutList()
        cl.mark(10)
        cl.mark(10)
        self.assertEqual(cl.cuts, [])

    def test_from_beginning_and_to_end(self):
        cl = CutList()
        cl.cut_from_beginning(35.5)
        cl.cut_to_end(5000)
        self.assertEqual(cl.cuts, [Cut(0, 35.5), Cut(5000, None)])

    def test_undo(self):
        cl = CutList()
        cl.mark(10)
        cl.mark(20)
        cl.mark(30)
        self.assertTrue(cl.undo())   # pending mark
        self.assertIsNone(cl.pending_start)
        self.assertTrue(cl.undo())   # cut
        self.assertEqual(cl.cuts, [])
        self.assertFalse(cl.undo())

    def test_invalid_cut(self):
        with self.assertRaises(ValueError):
            Cut(10, 5)
        with self.assertRaises(ValueError):
            Cut(-1, 5)


class Normalize(unittest.TestCase):
    def test_merge_overlap_and_touching(self):
        self.assertEqual(normalize([Cut(50, 60), Cut(10, 20), Cut(15, 30), Cut(30, 40)]),
                         [Cut(10, 40), Cut(50, 60)])

    def test_open_end_swallows_rest(self):
        self.assertEqual(normalize([Cut(100, None), Cut(150, 200), Cut(10, 20)]),
                         [Cut(10, 20), Cut(100, None)])


class KeepSegments(unittest.TestCase):
    def test_complement(self):
        cl = CutList([Cut(0, 35), Cut(100, 200), Cut(900, None)])
        self.assertEqual(cl.keep_segments(1000), [(35, 100), (200, 900)])
        self.assertAlmostEqual(cl.removed_duration(1000), 35 + 100 + 100)

    def test_no_cuts(self):
        self.assertEqual(CutList().keep_segments(60), [(0.0, 60)])

    def test_cut_beyond_duration(self):
        self.assertEqual(CutList([Cut(50, 70), Cut(80, 90)]).keep_segments(60), [(0.0, 50)])


class Serialization(unittest.TestCase):
    def test_json_roundtrip(self):
        cl = CutList([Cut(0, 35.5), Cut(130.2, None)], pending_start=12.0)
        back = CutList.from_json(cl.to_json())
        self.assertEqual(back.cuts, cl.cuts)
        self.assertEqual(back.pending_start, 12.0)

    def test_edl(self):
        cl = CutList([Cut(130.2, 415.36), Cut(5000, None)])
        edl = cl.to_edl(duration=6000)
        self.assertEqual(edl, "130.200\t415.360\t0\n5000.000\t6000.000\t0\n")
        self.assertEqual(CutList.from_edl(edl).cuts, [Cut(130.2, 415.36), Cut(5000, 6000)])

    def test_edl_ignores_other_actions_and_comments(self):
        text = "# comment\n10 20 0\n30 40 1\n50 60 3\n"
        self.assertEqual(CutList.from_edl(text).cuts, [Cut(10, 20), Cut(50, 60)])


if __name__ == "__main__":
    unittest.main()
