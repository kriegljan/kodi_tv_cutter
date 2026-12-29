import unittest

import helpers  # noqa: F401
from tvcutter.cutlist import Cut
from tvcutter.editor import MARK_END, MARK_START, Editor, PositionTracker
from tvcutter.timecode import parse_timecode


def kinds(effects):
    return [e.kind for e in effects]


class Playing(unittest.TestCase):
    def setUp(self):
        self.ed = Editor(25, 3600.0)

    def test_skip_seconds(self):
        self.assertEqual(self.ed.number(3, 100.0)[0].seconds, 110.0)
        self.assertEqual(self.ed.number(6, 100.0)[0].seconds, 130.0)
        self.assertEqual(self.ed.number(9, 100.0)[0].seconds, 220.0)
        self.assertEqual(self.ed.number(1, 100.0)[0].seconds, 90.0)
        self.assertEqual(self.ed.number(4, 100.0)[0].seconds, 70.0)
        self.assertEqual(self.ed.number(7, 100.0)[0].seconds, 0.0)   # clamped
        self.assertEqual(self.ed.number(9, 3550.0)[0].seconds, 3599.0)  # stops before the end

    def test_custom_steps(self):
        ed = Editor(25, 3600.0, second_steps=(5, 60, 300))
        self.assertEqual(ed.number(6, 100.0)[0].seconds, 160.0)


class Paused(unittest.TestCase):
    def setUp(self):
        self.ed = Editor(25, 3600.0)
        self.effects = self.ed.pause(130.2)   # frame 3255

    def test_pause_snaps_to_frame(self):
        self.assertTrue(self.ed.paused)
        self.assertEqual(self.ed.frame, 3255)
        self.assertEqual(kinds(self.effects), ["pause", "seek", "show_frame"])

    def test_frame_steps(self):
        for digit, expected in ((3, 3256), (6, 3261), (9, 3286), (1, 3285), (4, 3280), (7, 3255)):
            effects = self.ed.number(digit, 999.0)  # player time ignored while paused
            self.assertEqual(self.ed.frame, expected, digit)
            self.assertEqual(effects[-1].frame, expected)

    def test_custom_frame_steps(self):
        ed = Editor(50, 3600.0, frame_steps=(2, 10, 50))
        ed.pause(10.0)
        ed.number(9, 0)
        self.assertEqual(ed.frame, 550)

    def test_clamp(self):
        ed = Editor(25, 10.0)
        ed.pause(0.0)
        ed.number(7, 0)
        self.assertEqual(ed.frame, 0)
        ed.pause(9.99)
        ed.number(9, 0)
        self.assertEqual(ed.frame, 249)

    def test_resume_seeks_to_exact_frame(self):
        self.ed.number(3, 0)
        effects = self.ed.resume()
        self.assertFalse(self.ed.paused)
        self.assertEqual(kinds(effects), ["seek", "resume"])
        self.assertAlmostEqual(effects[0].seconds, 3256 / 25)


class Marks(unittest.TestCase):
    def test_videoredo_convention(self):
        """Cuts lie at the bar after the current frame: marks at 2:10.05 (last kept) and
        6:55.08 (last frame of the ad) remove [3256, 10384) - VideoRedo: last kept 2:10.05,
        first kept 6:55.09."""
        ed = Editor(25, 3600.0)
        last_kept = parse_timecode("02:10.05", 25)
        first_kept = parse_timecode("06:55.09", 25)
        ed.pause(last_kept / 25)
        self.assertEqual(ed.number(5, 0)[0].text, "start")
        ed.goto_frame(first_kept - 1)
        effects = ed.number(5, 0)
        self.assertEqual(kinds(effects), ["notify", "cut_completed"])
        self.assertEqual(effects[0].frame, first_kept)        # message: "kept again from ..."
        cut = effects[1].cut
        self.assertEqual(ed.time_frame(cut.start), last_kept + 1)
        self.assertEqual(ed.time_frame(cut.end), first_kept)
        self.assertFalse(ed.is_removed(last_kept))
        self.assertTrue(ed.is_removed(last_kept + 1))
        self.assertTrue(ed.is_removed(first_kept - 1))
        self.assertFalse(ed.is_removed(first_kept))
        self.assertEqual(ed.mark_frames(), [last_kept, first_kept - 1])   # the frames before the bars

    def test_pending_mark_tints_following_frames(self):
        ed = Editor(25, 3600.0)
        ed.pause(10.0)            # frame 250 = last kept
        ed.number(5, 0)
        self.assertFalse(ed.is_removed(250, pending=True))
        self.assertTrue(ed.is_removed(251, pending=True))
        self.assertFalse(ed.is_removed(251))   # not part of a finished cut yet

    def test_mark_while_playing_uses_player_time(self):
        ed = Editor(25, 3600.0)
        ed.number(5, 100.0)
        ed.number(5, 200.0)
        self.assertEqual(ed.cutlist.cuts, [Cut(100.04, 200.04)])

    def test_end_before_start_rejected(self):
        ed = Editor(25, 3600.0)
        ed.number(5, 100.0)
        self.assertEqual(ed.number(5, 100.0)[0].text, "invalid")
        self.assertIsNotNone(ed.cutlist.pending_start)

    def test_undo(self):
        ed = Editor(25, 3600.0)
        ed.number(5, 100.0)
        self.assertEqual(ed.number(2, 0)[0].text, "undone")
        self.assertIsNone(ed.cutlist.pending_start)
        self.assertEqual(ed.number(2, 0)[0].text, "nothing")

    def test_jump_next_mark(self):
        ed = Editor(25, 3600.0)
        ed.number(5, 100.0)
        ed.number(5, 200.0)
        effects = ed.number(0, 50.0)       # playing -> pauses at first mark
        self.assertTrue(ed.paused)
        self.assertEqual(ed.frame, 2500)   # last kept frame
        self.assertIn("show_frame", kinds(effects))
        ed.number(0, 0)
        self.assertEqual(ed.frame, 5000)   # frame before the end of the cut (5001)
        ed.number(0, 0)
        self.assertEqual(ed.frame, 2500)   # wraps around

    def test_set_cut_end(self):
        ed = Editor(25, 3600.0)
        ed.number(5, 130.2)
        cut = ed.number(5, 334.8)[1].cut
        new = ed.set_cut_end(cut, 415.36)
        self.assertEqual(ed.cutlist.cuts, [new])
        self.assertEqual(new.end, 415.36)

    def test_key_8_toggles_pause(self):
        self.assertEqual(kinds(Editor(25, 60).number(8, 0)), ["toggle_pause"])

    def test_start_cut_at_beginning(self):
        ed = Editor(50, 3600.0)
        ed.cutlist.pending_start = 0.0      # default: recording starts with a cut
        self.assertEqual(ed.mark_frames(), [])
        ed.pause(35.48)                     # frame 1774 = last frame before the movie
        effects = ed.number(5, 0)
        self.assertEqual(effects[1].cut, Cut(0.0, 35.5))
        self.assertTrue(ed.is_removed(1774))
        self.assertFalse(ed.is_removed(1775))


class MovedMarks(unittest.TestCase):
    """Marks snapped to a scene cut by the background (Editor.move_mark); marks are
    given as boundaries: start = first removed frame, end = first kept frame."""

    def setUp(self):
        self.ed = Editor(25, 3600.0)
        self.ed.pause(130.2)                     # frame 3255 = last kept
        self.ed.number(5, 0)                     # pending start at boundary 3256

    def test_pending_start_moves_and_undo_moves_it_back(self):
        ed = self.ed
        self.assertTrue(ed.move_mark(MARK_START, 3256, 3250))
        self.assertEqual(ed.time_frame(ed.cutlist.pending_start), 3250)
        effects = ed.number(2, 0)                 # undo: back to where the user marked
        self.assertEqual((effects[0].text, effects[0].frame), ("moved_back", 3255))
        self.assertEqual(ed.time_frame(ed.cutlist.pending_start), 3256)
        self.assertEqual(ed.number(2, 0)[0].text, "undone")      # then the mark itself
        self.assertIsNone(ed.cutlist.pending_start)

    def test_end_of_a_cut_moves(self):
        ed = self.ed
        ed.goto_frame(8369)                       # last frame of the ad: the cut ends at boundary 8370
        ed.number(5, 0)
        self.assertTrue(ed.move_mark(MARK_END, 8370, 8372))
        self.assertEqual(ed.time_frame(ed.cutlist.cuts[0].end), 8372)
        self.assertEqual(ed.find_cut(MARK_END, 8372), ed.cutlist.cuts[0])
        self.assertIsNone(ed.find_cut(MARK_END, 8370))
        effects = ed.number(2, 0)
        self.assertEqual((effects[0].text, effects[0].frame), ("moved_back", 8369))   # frame before the bar
        self.assertEqual(ed.time_frame(ed.cutlist.cuts[0].end), 8370)

    def test_start_of_a_completed_cut_moves(self):
        ed = self.ed
        ed.goto_frame(8370)
        ed.number(5, 0)                           # the start snap arrives after the end mark
        self.assertTrue(ed.move_mark(MARK_START, 3256, 3260))
        self.assertEqual(ed.time_frame(ed.cutlist.cuts[0].start), 3260)

    def test_missing_or_emptying_moves_are_refused(self):
        ed = self.ed
        self.assertFalse(ed.move_mark(MARK_START, 4000, 4001))    # no such mark
        self.assertFalse(ed.move_mark(MARK_START, 3256, 3256))    # no change
        ed.goto_frame(3299)
        ed.number(5, 0)                           # cut [3256, 3300)
        self.assertFalse(ed.move_mark(MARK_END, 3300, 3256))      # end at/before start
        self.assertFalse(ed.move_mark(MARK_START, 3256, 3300))
        self.assertEqual(ed.number(2, 0)[0].text, "undone")       # normal undo: nothing was moved

    def test_new_mark_forgets_the_move(self):
        ed = self.ed
        ed.move_mark(MARK_START, 3256, 3250)
        ed.goto_frame(8370)
        ed.number(5, 0)                           # end mark: undo now drops the cut
        self.assertEqual(ed.number(2, 0)[0].text, "undone")
        self.assertEqual(ed.cutlist.cuts, [])

    def test_mark_removed_meanwhile_falls_back_to_normal_undo(self):
        ed = self.ed
        ed.move_mark(MARK_START, 3256, 3250)
        ed.cutlist.pending_start = None           # e.g. deleted
        self.assertEqual(ed.number(2, 0)[0].text, "nothing")


class Tracker(unittest.TestCase):
    """Kodi reports the old position for a while after seekTime()."""

    def setUp(self):
        self.now = 100.0
        self.tr = PositionTracker(clock=lambda: self.now)

    def test_pending_expires_without_readings(self):
        """Nobody reads the position (paused): the seek must not stay pending forever."""
        self.tr.seek(100.0)
        self.assertTrue(self.tr.pending)
        self.now += self.tr.timeout + 0.1
        self.assertFalse(self.tr.pending)

    def test_stale_position_after_seek_is_ignored(self):
        self.tr.seek(140.0)                         # user pressed 9 at t=20
        self.assertEqual(self.tr.position(20.3, playing=True), 140.0)
        self.now += 0.5
        self.assertAlmostEqual(self.tr.position(20.8, playing=True), 140.5)
        self.assertTrue(self.tr.pending)

    def test_caught_up(self):
        self.tr.seek(140.0)
        self.now += 0.4
        self.assertEqual(self.tr.position(139.6, playing=True), 139.6)  # Kodi landed on a keyframe
        self.assertFalse(self.tr.pending)
        self.now += 10.4
        self.assertEqual(self.tr.position(150.0, playing=True), 150.0)

    def test_quick_consecutive_seeks_accumulate(self):
        ed = Editor(25, 3600.0)
        t = self.tr.position(20.0, True)
        for _ in range(3):                          # 9, 9, 9 pressed quickly
            target = ed.number(9, t)[0].seconds
            self.tr.seek(target)
            t = self.tr.position(20.0, True)        # Kodi still says 20
        self.assertEqual(t, 380.0)

    def test_kodi_time_code_jump_is_ignored(self):
        """'9' + pause key: Kodi jumps to 00:00:09 by itself."""
        self.assertEqual(self.tr.position(180.0, playing=True), 180.0)
        self.now += 0.3
        self.assertEqual(self.tr.position(180.3, playing=True), 180.3)
        self.now += 0.3
        self.assertAlmostEqual(self.tr.position(9.0, playing=True), 180.6)
        self.assertTrue(self.tr.unexpected_jump)

    def test_allowed_jump(self):
        self.tr.position(180.0, True)
        self.tr.allow_jumps(2.0)
        self.now += 0.3
        self.assertEqual(self.tr.position(150.0, True), 150.0)   # Kodi's own 30 s skip back
        self.assertFalse(self.tr.unexpected_jump)
        self.now += 3.0
        self.assertAlmostEqual(self.tr.position(9.0, True), 153.0)  # grace over -> protected again

    def test_paused_position_does_not_advance(self):
        self.tr.position(50.0, playing=False)
        self.now += 10
        self.assertEqual(self.tr.position(50.0, playing=False), 50.0)
        self.assertFalse(self.tr.unexpected_jump)

    def test_slow_drift_absorbed(self):
        t = 100.0
        self.tr.position(t, True)
        for _ in range(30):                     # Kodi lags 0.1 s per 0.3 s tick (buffering)
            self.now += 0.3
            t += 0.2
            self.assertAlmostEqual(self.tr.position(t, True), t)
        self.assertFalse(self.tr.unexpected_jump)

    def test_timeout(self):
        self.tr.seek(140.0)
        self.now += 6
        self.assertEqual(self.tr.position(20.0, playing=True), 20.0)


class Timeline(unittest.TestCase):
    def test_pixels(self):
        ed = Editor(25, 1000.0)
        ed.cutlist.add(Cut(100, 200))
        ranges, pos = ed.timeline(1000, 500.0)
        self.assertEqual(ranges, [(100, 200)])
        self.assertEqual(pos, 500)


if __name__ == "__main__":
    unittest.main()
