"""Editor logic of the cutting screen (VideoRedo-style), independent of Kodi.

Keys (number keys of the remote):

    playing:  1/4/7 = back   10/30/120 s     3/6/9 = forward   10/30/120 s
    paused:   1/4/7 = back    1/5/25 frames  3/6/9 = forward    1/5/25 frames
    5 = set mark (alternates: start of the ad / end of the ad)
    2 = undo     0 = jump to next mark     8 / pause key = play/pause

While paused, the *editor* owns the exact position as a frame index (the
frames shown are decoded by ffmpeg, so they are exact even if Kodi's seek is
not). While playing, Kodi's player time is the position.

Cuts lie *between* frames: the position is frame F (the big picture), the cut
bar of the frame strip lies after it, between F and F+1. A mark cuts at the
bar: the 1st mark keeps F as the last frame before the ad, the 2nd removes F
as the last frame of the ad. Marks at F = N and F = M-1 remove the frames
``[N+1, M)``, i.e. seconds ``[(N+1)/fps, M/fps)`` (VideoRedo's cut lists say
"last kept N, first kept M"). Every jump to a mark or cut shows the frame
before it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from fractions import Fraction

from .cutlist import Cut, CutList

BACK_KEYS = (1, 4, 7)
FORWARD_KEYS = (3, 6, 9)
END_GUARD = 1.0   # seconds: skipping while playing stops this far before the end
MARK_START, MARK_END = "start", "end"   # the two marks of a cut (see move_mark)


@dataclass
class Effect:
    """Instruction for the UI layer."""
    kind: str            # "seek" | "show_frame" | "notify" | "toggle_pause" | "pause" | "resume" | "cut_completed"
    seconds: float = 0.0
    frame: int = 0
    text: str = ""
    cut: Cut | None = None


class Editor:
    def __init__(self, fps, duration: float, cutlist: CutList | None = None,
                 frame_steps=(1, 5, 25), second_steps=(10, 30, 120), video_offset: float = 0.0):
        self.fps = Fraction(fps).limit_denominator(1001)
        self.duration = duration
        self.cutlist = cutlist or CutList()
        self.frame_steps = tuple(frame_steps)
        self.second_steps = tuple(second_steps)
        self.paused = False
        self.frame = 0
        self.last_frame = max(0, int(duration * self.fps) - 1)
        self._moved = None   # (kind, from, to): the last mark moved by the background (undo moves it back)

    # --------------------------------------------------------- conversions
    def frame_time(self, frame: int) -> float:
        return float(Fraction(frame) / self.fps)

    def time_frame(self, seconds: float) -> int:
        return self._clamp(round(Fraction(seconds).limit_denominator(10 ** 6) * self.fps))

    def _clamp(self, frame: int) -> int:
        return max(0, min(self.last_frame, frame))

    # --------------------------------------------------------- play/pause
    def pause(self, player_time: float) -> list[Effect]:
        self.paused = True
        self.frame = self.time_frame(player_time)
        return [Effect("pause"), Effect("seek", seconds=self.frame_time(self.frame)),
                Effect("show_frame", frame=self.frame)]

    def resume(self) -> list[Effect]:
        self.paused = False
        return [Effect("seek", seconds=self.frame_time(self.frame)), Effect("resume")]

    def toggle_pause(self, player_time: float) -> list[Effect]:
        return self.resume() if self.paused else self.pause(player_time)

    # --------------------------------------------------------- keys
    def number(self, digit: int, player_time: float) -> list[Effect]:
        if digit in BACK_KEYS or digit in FORWARD_KEYS:
            sign = -1 if digit in BACK_KEYS else 1
            level = (BACK_KEYS if sign < 0 else FORWARD_KEYS).index(digit)
            if self.paused:
                return self.goto_frame(self.frame + sign * self.frame_steps[level])
            target = player_time + sign * self.second_steps[level]
            target = min(max(0.0, target), max(0.0, self.duration - END_GUARD))
            return [Effect("seek", seconds=target)]
        if digit == 5:
            return self.mark(player_time)
        if digit == 2:
            return self.undo()
        if digit == 0:
            return self.jump_next_mark(player_time)
        if digit == 8:
            return [Effect("toggle_pause")]
        return []

    def goto_frame(self, frame: int) -> list[Effect]:
        self.frame = self._clamp(frame)
        return [Effect("seek", seconds=self.frame_time(self.frame)),
                Effect("show_frame", frame=self.frame)]

    def current_frame(self, player_time: float) -> int:
        return self.frame if self.paused else self.time_frame(player_time)

    # --------------------------------------------------------- marks
    def mark(self, player_time: float) -> list[Effect]:
        frame = self.current_frame(player_time)
        cl = self.cutlist
        self._moved = None
        # the cut lies at the bar after the current frame
        if cl.pending_start is None:
            # current frame = last kept frame before the ad
            cl.pending_start = self.frame_time(frame + 1)
            return [Effect("notify", frame=frame, text="start")]
        start = cl.pending_start
        end = self.frame_time(frame + 1)  # current frame = last frame of the ad
        if end <= start:
            return [Effect("notify", frame=frame, text="invalid")]
        cl.pending_start = None
        cut = Cut(start, end)
        cl.add(cut)
        # notify the first kept frame: the cut list shows "last kept >> first kept"
        return [Effect("notify", frame=frame + 1, text="end"), Effect("cut_completed", cut=cut)]

    def undo(self) -> list[Effect]:
        moved, self._moved = self._moved, None
        if moved is not None and self._move(moved[0], moved[2], moved[1]):
            return [Effect("notify", frame=moved[1] - 1, text="moved_back")]   # frame before the bar
        return [Effect("notify", text="undone" if self.cutlist.undo() else "nothing")]

    # marks are identified by their *boundary* frame (first removed frame for the
    # start of a cut, first kept frame for its end), as the cut detection uses them
    def move_mark(self, kind: str, old: int, new: int) -> bool:
        """Move a mark that was set before (snapped to a detected scene cut by a
        background job). The next undo moves it back. False if the mark no longer
        exists (the user changed it meanwhile) or the move would empty its cut."""
        if old == new or not self._move(kind, old, new):
            return False
        self._moved = (kind, old, new)
        return True

    def _move(self, kind: str, old: int, new: int) -> bool:
        cl = self.cutlist
        old_t, new_t = self.frame_time(old), self.frame_time(new)
        eps = float(Fraction(1, 2) / self.fps)
        if kind == MARK_START:
            if cl.pending_start is not None and abs(cl.pending_start - old_t) < eps:
                cl.pending_start = new_t
                return True
            for c in cl.cuts:
                if abs(c.start - old_t) < eps:
                    if c.end is not None and c.end <= new_t:
                        return False
                    self._replace(c, Cut(new_t, c.end))
                    return True
            return False
        for c in cl.cuts:
            if c.end is not None and abs(c.end - old_t) < eps:
                if new_t <= c.start:
                    return False
                self._replace(c, Cut(c.start, new_t))
                return True
        return False

    def _replace(self, old: Cut, new: Cut) -> None:
        self.cutlist.cuts = [c for c in self.cutlist.cuts if c != old]
        self.cutlist.add(new)

    def find_cut(self, kind: str, boundary: int) -> Cut | None:
        """The complete cut whose start (MARK_START) / end (MARK_END) is at *boundary*."""
        t = self.frame_time(boundary)
        eps = float(Fraction(1, 2) / self.fps)
        for c in self.cutlist.cuts:
            value = c.start if kind == MARK_START else c.end
            if value is not None and abs(value - t) < eps:
                return c
        return None

    def set_cut_end(self, cut: Cut, new_end: float) -> Cut:
        """Replace the end of *cut* (e.g. after repeat detection)."""
        self._moved = None
        self.cutlist.cuts = [c for c in self.cutlist.cuts if c != cut]
        new = Cut(cut.start, new_end)
        self.cutlist.add(new)
        return new

    def mark_frames(self) -> list[int]:
        """The frame before each mark (the position that shows the mark's cut bar), sorted."""
        frames = []
        for c in self.cutlist.cuts:
            if c.start > 0:
                frames.append(self.time_frame(c.start) - 1)
            if c.end is not None:
                frames.append(self.time_frame(c.end) - 1)
        if self.cutlist.pending_start is not None and self.cutlist.pending_start > 0:
            frames.append(self.time_frame(self.cutlist.pending_start) - 1)
        return sorted(set(frames))

    def jump_next_mark(self, player_time: float) -> list[Effect]:
        marks = self.mark_frames()
        if not marks:
            return [Effect("notify", text="nothing")]
        here = self.current_frame(player_time)
        target = next((m for m in marks if m > here), marks[0])
        if self.paused:
            return self.goto_frame(target)
        self.frame = target
        return self.pause(self.frame_time(target))

    # --------------------------------------------------------- display helpers
    def is_removed(self, frame: int, pending: bool = False) -> bool:
        """Frame lies in a cut; with *pending*, frames after an open mark count too."""
        t = self.frame_time(frame)
        if pending and self.cutlist.pending_start is not None and t >= self.cutlist.pending_start - 1e-9:
            return True
        return any(c.start <= t < (c.end if c.end is not None else float("inf"))
                   for c in self.cutlist.cuts)

    def timeline(self, width: int, player_time: float) -> tuple[list[tuple[int, int]], int]:
        """Pixel ranges of removed parts and the position marker for a bar of *width*."""
        if self.duration <= 0:
            return [], 0
        scale = width / self.duration
        ranges = []
        for c in self.cutlist.cuts:
            end = c.end_or(self.duration)
            x0, x1 = int(c.start * scale), max(int(c.start * scale) + 2, int(end * scale))
            ranges.append((x0, min(width, x1)))
        pos_t = self.frame_time(self.frame) if self.paused else player_time
        return ranges, max(0, min(width - 1, int(pos_t * scale)))


class PositionTracker:
    """Reliable playback position despite two Kodi behaviours (measured, Kodi 21):

    1. After ``Player.seekTime()`` Kodi keeps reporting the *old* position for a
       moment. Pausing quickly after skipping then used the stale time.
    2. Kodi's built-in "jump to time" input is active during playback in every
       window: digits are collected as a time code and the pause/play key
       confirms it ("9" + pause -> 00:00:09). Kodi handles the keys before the
       add-on and an add-on cannot block that.

    The tracker keeps an *anchor* (last trusted position + clock). While a seek
    of ours is pending it answers with the seek target. Otherwise a reading that
    jumps away from the anchor (+ elapsed time while playing) is treated as an
    unexpected jump: the expected position is returned and ``unexpected_jump``
    is set so the caller can move Kodi back. Slow drift (buffering) is absorbed
    because the anchor follows every plausible reading.
    """

    def __init__(self, clock=None, tolerance: float = 2.0, timeout: float = 5.0, jump: float = 3.0):
        self.clock = clock or time.monotonic
        self.tolerance = tolerance
        self.timeout = timeout
        self.jump = jump
        self._pending = None   # (target, issued_at)
        self._anchor = None    # (position, at)
        self._grace_until = 0.0
        self.unexpected_jump = False

    def seek(self, target: float) -> None:
        now = self.clock()
        self._pending = (target, now)
        self._anchor = (target, now)

    def reset(self) -> None:
        """Forget everything (playback (re)started)."""
        self._pending = None
        self._anchor = None
        self._grace_until = 0.0

    def allow_jumps(self, seconds: float = 2.0) -> None:
        """Accept any reading for a while (a jump the user asked Kodi for)."""
        self._pending = None
        self._grace_until = self.clock() + seconds

    def position(self, raw: float, playing: bool) -> float:
        now = self.clock()
        if self._pending is not None:
            target, issued = self._pending
            age = now - issued
            expected = target + (age if playing else 0.0)
            if abs(raw - expected) <= self.tolerance or age > self.timeout:
                self._pending = None
                self._anchor = (raw, now)
                return raw
            return expected
        if self._anchor is not None and now >= self._grace_until:
            pos, at = self._anchor
            expected = pos + (now - at if playing else 0.0)
            if abs(raw - expected) > self.jump:
                self.unexpected_jump = True
                self._anchor = (expected, now)
                return expected
        self._anchor = (raw, now)
        return raw

    @property
    def pending(self) -> bool:
        """A seek of ours is not confirmed yet (at most *timeout* seconds)."""
        return self._pending is not None and self.clock() - self._pending[1] <= self.timeout
