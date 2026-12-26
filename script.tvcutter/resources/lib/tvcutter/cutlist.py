"""Cut list model.

A cut list is a set of *removed* ranges ``[start, end)`` in seconds relative to
the start of the recording (the same time base as Kodi's ``Player.getTime()``
and ffmpeg's input ``-ss``).  ``end=None`` means "until the end of the file".

Remote-control workflow: the user presses *mark* repeatedly; marks alternate
between "cut starts here" (ad begins) and "cut ends here" (movie resumes).
Explicit helpers exist for "cut from beginning" and "cut to end".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Iterable

# Kodi EDL actions: 0 = cut (skipped, removed from duration), 3 = commercial break
EDL_CUT = 0
EDL_COMMERCIAL = 3


@dataclass(frozen=True, order=True)
class Cut:
    start: float
    end: float | None = None  # None = to end of file

    def __post_init__(self):
        if self.start < 0:
            raise ValueError("cut start must be >= 0")
        if self.end is not None and self.end <= self.start:
            raise ValueError(f"cut end {self.end} must be after start {self.start}")

    def end_or(self, duration: float) -> float:
        return duration if self.end is None else min(self.end, duration)


@dataclass
class CutList:
    cuts: list[Cut] = field(default_factory=list)
    pending_start: float | None = None  # a "cut starts here" mark awaiting its end

    # ----------------------------------------------------------- editing
    def mark(self, t: float) -> str:
        """Toggle mark at time *t*. Returns ``"start"`` or ``"end"``."""
        if self.pending_start is None:
            self.pending_start = t
            return "start"
        start, end = sorted((self.pending_start, t))
        self.pending_start = None
        if end > start:
            self.add(Cut(start, end))
        return "end"

    def cut_from_beginning(self, t: float) -> None:
        if t > 0:
            self.add(Cut(0.0, t))

    def cut_to_end(self, t: float) -> None:
        self.add(Cut(t, None))

    def add(self, cut: Cut) -> None:
        self.cuts.append(cut)
        self.cuts = normalize(self.cuts)

    def remove_at(self, index: int) -> Cut:
        return self.cuts.pop(index)

    def undo(self) -> bool:
        """Drop the pending mark, or else the most recently added cut."""
        if self.pending_start is not None:
            self.pending_start = None
            return True
        if self.cuts:
            # cuts are sorted; "most recent" is not tracked - drop the last one
            self.cuts.pop()
            return True
        return False

    # ----------------------------------------------------------- queries
    def keep_segments(self, duration: float) -> list[tuple[float, float]]:
        """Complement of the cuts within ``[0, duration)``."""
        segments = []
        pos = 0.0
        for cut in normalize(self.cuts):
            if cut.start >= duration:
                break
            if cut.start > pos:
                segments.append((pos, cut.start))
            pos = max(pos, cut.end_or(duration))
        if pos < duration:
            segments.append((pos, duration))
        return segments

    def removed_duration(self, duration: float) -> float:
        return duration - sum(e - s for s, e in self.keep_segments(duration))

    # ----------------------------------------------------------- (de)serialize
    def to_json(self) -> str:
        return json.dumps({
            "version": 1,
            "cuts": [asdict(c) for c in self.cuts],
            "pending_start": self.pending_start,
        }, indent=1)

    @classmethod
    def from_json(cls, text: str) -> "CutList":
        data = json.loads(text)
        return cls(cuts=normalize(Cut(c["start"], c["end"]) for c in data.get("cuts", [])),
                   pending_start=data.get("pending_start"))

    def to_edl(self, duration: float | None = None, action: int = EDL_CUT) -> str:
        """Kodi/MPlayer EDL: ``start end action`` per line, seconds."""
        lines = []
        for cut in self.cuts:
            end = cut.end
            if end is None:
                if duration is None:
                    end = 10 ** 6  # Kodi clamps to the file end
                else:
                    end = duration
            lines.append(f"{cut.start:.3f}\t{end:.3f}\t{action}")
        return "\n".join(lines) + ("\n" if lines else "")

    @classmethod
    def from_edl(cls, text: str) -> "CutList":
        cuts = []
        for line in text.splitlines():
            parts = line.split()
            if len(parts) < 2 or line.lstrip().startswith("#"):
                continue
            action = int(parts[2]) if len(parts) > 2 else EDL_CUT
            if action in (EDL_CUT, EDL_COMMERCIAL):
                cuts.append(Cut(float(parts[0]), float(parts[1])))
        return cls(cuts=normalize(cuts))


def normalize(cuts: Iterable[Cut]) -> list[Cut]:
    """Sort cuts and merge overlapping/touching ranges."""
    result: list[Cut] = []
    for cut in sorted(cuts, key=lambda c: (c.start, float("inf") if c.end is None else c.end)):
        if result:
            last = result[-1]
            if last.end is None or cut.start <= last.end:
                if last.end is None or cut.end is None:
                    merged_end = None
                else:
                    merged_end = max(last.end, cut.end)
                result[-1] = Cut(last.start, merged_end)
                continue
        result.append(cut)
    return result
