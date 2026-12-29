"""Building and running ffmpeg cut jobs.

Strategy "copy" (implemented): every kept segment is stream-copied into a
temporary .ts, then all segments are joined with the concat demuxer.  Accuracy
is limited to keyframes (GOP length, typically 0.5-1 s on DVB).

Strategy "smart" (planned): re-encode only the partial GOPs at the cut points,
stream-copy the rest -> frame-accurate cuts at low CPU cost.

All commands are argv lists (never ``shell=True``): recording names contain
spaces, commas, umlauts and ``!``.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable, Sequence

from . import fsutil

# video, all audio, DVB subtitles if present. Teletext/EPG data streams are dropped
# by default because they frequently break stream-copy remuxing.
DEFAULT_MAPS = ("-map", "0:v:0", "-map", "0:a?", "-map", "0:s?")


@dataclass
class Step:
    argv: list[str]
    description: str
    duration: float = 0.0  # media seconds processed, for progress weighting


@dataclass
class CutPlan:
    steps: list[Step]
    work_dir: str
    output: str
    concat_list: str = ""           # content to write to concat_list_path before the last step
    concat_list_path: str = ""
    temp_files: list[str] = field(default_factory=list)
    segments: list[tuple[float, float]] = field(default_factory=list)  # actually kept (after snapping)

    @property
    def total_duration(self) -> float:
        return sum(s.duration for s in self.steps) or 1.0


# Audio/subtitle packets more than 2 s before the requested start are dropped. Measured:
# the last PES of a track that ends (an audio-description track after its programme)
# stays pending in ffmpeg's demuxer from probing the file start and comes out when the
# part ends - with its old timestamps. make_zero then moved the whole part by seconds
# (a gap in the joined movie, sound 6 s ahead of the picture). Real packets near the
# keyframe are at most ~0.6 s early (timestamps here are relative to the seek point).
STRAY_FILTER = ("-bsf:a", "noise=drop=lt(pts\\,-180000)", "-bsf:s", "noise=drop=lt(pts\\,-180000)")

# safety margin at segment boundaries: far below half a frame (10 ms at 50 fps),
# far above float/90 kHz rounding errors
EDGE_MARGIN = 0.004


def _fmt(t: float) -> str:
    return f"{t:.3f}"


def concat_escape(path: str) -> str:
    """Quote a path for an ffmpeg concat list file."""
    return "'" + path.replace("'", "'\\''") + "'"


def snap_segments(segments: Sequence[tuple[float, float]], keyframes) -> list[tuple[float, float]]:
    """Move each segment start to the first keyframe at or after it (stream copy
    can only start at keyframes; moving forward never lets ad frames in).
    Segments that contain no keyframe are dropped."""
    snapped = []
    for start, end in segments:
        if start > 1e-6:
            k = keyframes.at_or_after(start)
            if k is None or k >= end:
                continue
            start = k
        snapped.append((start, end))
    return snapped


def build_copy_plan(src: str, segments: Sequence[tuple[float, float]], output: str,
                    work_dir: str | None = None, ffmpeg: str = "ffmpeg",
                    maps: Sequence[str] = DEFAULT_MAPS, offset: float = 0.0,
                    keyframes=None) -> CutPlan:
    """Plan a keyframe-accurate stream-copy cut keeping *segments*.

    Segment times are relative to the first video frame; *offset*
    (``MediaInfo.video_offset``) converts them to ffmpeg's container-relative
    ``-ss``. With *keyframes* (seek.KeyframeIndex) segment starts are snapped
    to keyframes and seeking is exact (see seek.py); without, a plain input
    seek is used (lands on the next keyframe after the start on MPEG-TS).
    """
    if not segments:
        raise ValueError("nothing to keep")
    if os.path.abspath(src) == os.path.abspath(output):
        raise ValueError("output must differ from input")
    if keyframes is not None:
        segments = snap_segments(segments, keyframes)
        if not segments:
            raise ValueError("nothing to keep")
    work_dir = work_dir or fsutil.from_os(tempfile.mkdtemp(
        prefix=b"tvcutter-", dir=fsutil.os_path(os.path.dirname(output)) if os.path.dirname(output) else None))
    # warnings too: logged (condensed) for the diagnosis of a bad cut
    common = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "warning", "-progress", "pipe:1"]
    steps, temp_files = [], []
    for i, (start, end) in enumerate(segments):
        part = os.path.join(work_dir, f"part{i:03d}.ts")
        temp_files.append(part)
        if keyframes is not None and start > 1e-6:
            # Measured (ffmpeg 8, MPEG-TS, stream copy): input -ss lands on the first
            # keyframe after the requested point, and output -t counts from the
            # requested point. Requesting the midpoint between the previous keyframe
            # and the wanted one lands exactly on it, even with very short GOPs.
            prev = keyframes.at_or_before(start - 1e-3)
            req = (prev + start) / 2 if prev < start else max(0.0, start - 0.02)
            seek = ["-ss", _fmt(req + offset), "-i", src]
        elif start > 1e-6:
            req = start
            seek = ["-ss", _fmt(start + offset), "-i", src]
        else:
            req = 0.0
            seek = ["-i", src]
        # end: packets are cut in decode order, so with B-frames a few frames after
        # `end` may remain (MPEG-2: ~1, H.264: up to ~10). Exact ends need smart cut.
        argv = common + ["-fflags", "+genpts", *seek, "-t", _fmt(end - req - EDGE_MARGIN), *maps,
                         "-c", "copy", *STRAY_FILTER, "-avoid_negative_ts", "make_zero", "-f", "mpegts", part]
        steps.append(Step(argv, f"segment {i + 1}/{len(segments)}", end - start))
    list_path = os.path.join(work_dir, "concat.txt")
    concat_list = "".join(f"file {concat_escape(p)}\n" for p in temp_files)
    temp_files.append(list_path)
    total = sum(e - s for s, e in segments)
    steps.append(Step(common + ["-f", "concat", "-safe", "0", "-i", list_path,
                                "-map", "0", "-c", "copy", "-f", "mpegts", output],
                      "joining", total))
    plan = CutPlan(steps, work_dir, output, concat_list, list_path, temp_files)
    plan.segments = list(segments)
    return plan


class Cancelled(Exception):
    pass


def condense(stderr: str, limit: int = 12, seen: set | None = None) -> list[str]:
    """ffmpeg's messages for the log: each kind once, with a count. Numbers and
    addresses are ignored when grouping ("Packet corrupt (stream = 1, dts = 123)").
    Kinds in *seen* are left out, new ones are added to it (one cut opens the
    recording several times - the same decoder messages each time)."""
    counts: dict[str, int] = {}
    first: dict[str, str] = {}
    for line in stderr.splitlines():
        line = line.strip()
        if not line:
            continue
        key = re.sub(r"0x[0-9a-fA-F]+|\d+(\.\d+)?", "#", line)
        if seen is not None and key in seen and key not in counts:
            continue
        if key not in counts:
            counts[key], first[key] = 0, line[:300]
        counts[key] += 1
    lines = [f"{counts[k]}x {first[k]}" if counts[k] > 1 else first[k] for k in counts]
    if seen is not None:
        seen.update(counts)
    if len(lines) > limit:
        lines = lines[:limit] + [f"... and {len(lines) - limit} more kinds of messages"]
    return lines


def describe_ffmpeg(ffmpeg: str) -> str:
    """'ffmpeg version 7.1.1 ...; libx264 yes, libx265 no' for the log."""
    try:
        version = subprocess.run(fsutil.argv([ffmpeg, "-hide_banner", "-version"]), capture_output=True,
                                 timeout=15).stdout.decode("utf-8", "replace").strip().splitlines()
        encoders = subprocess.run(fsutil.argv([ffmpeg, "-hide_banner", "-encoders"]), capture_output=True,
                                  timeout=15).stdout.decode("utf-8", "replace")
    except Exception as e:  # missing, not executable, hanging
        return f"{ffmpeg}: cannot run it ({e})"
    have = {name: "yes" if re.search(rf"\s{name}\s", encoders) else "no" for name in ("libx264", "libx265")}
    return f"{version[0] if version else '?'}; libx264 {have['libx264']}, libx265 {have['libx265']}"


def popen_low_priority(argv: list[str], nice: int = 15, **kwargs) -> subprocess.Popen:
    """Start a child process and lower its CPU priority so Kodi stays responsive.

    ``preexec_fn`` cannot be used: Kodi runs add-ons in Python sub-interpreters,
    where it raises RuntimeError (Python >= 3.8). The priority is therefore set
    from the parent right after the start.
    """
    proc = subprocess.Popen(fsutil.argv(argv), **kwargs)
    if nice > 0 and hasattr(os, "setpriority"):
        try:
            os.setpriority(os.PRIO_PROCESS, proc.pid, nice)
        except OSError:
            pass
    return proc


def run_low_priority(argv: list[str], nice: int = 15, timeout: float | None = None,
                     should_cancel: Callable[[], bool] | None = None,
                     on_stderr: Callable[[str], None] | None = None) -> bytes:
    """Run to completion, return stdout; raise RuntimeError with stderr on failure.

    With *should_cancel* the process is killed (Cancelled) as soon as it returns
    True - checked every 0.25 s, so a long stream copy stops right away.
    *on_stderr* gets the messages of a successful run (if there are any)."""
    with tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as out_file:
        stdout = out_file if should_cancel else subprocess.PIPE
        proc = popen_low_priority(argv, nice, stdout=stdout, stderr=err)
        try:
            if should_cancel is None:
                out, _ = proc.communicate(timeout=timeout)
            else:
                end = None if timeout is None else time.monotonic() + timeout
                while True:
                    try:
                        proc.wait(timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        if should_cancel():
                            raise Cancelled()
                        if end is not None and time.monotonic() > end:
                            raise
                out_file.seek(0)
                out = out_file.read()
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        err.seek(0)
        messages = err.read().decode("utf-8", "replace")
        if proc.returncode != 0:
            raise RuntimeError(f"{os.path.basename(argv[0])} failed: {messages.strip()[-2000:]}")
        if on_stderr is not None and messages.strip():
            on_stderr(messages)
        return out


def run_plan(plan: CutPlan, progress: Callable[[float, str], None] | None = None,
             should_cancel: Callable[[], bool] | None = None, keep_temp: bool = False,
             nice: int = 15, log: Callable[[str], None] | None = None) -> None:
    """Execute *plan*. ``progress(fraction, description)`` is called regularly;
    *log* gets ffmpeg's warnings per step (condensed).

    On failure or cancellation the partial output is removed.
    """
    done = 0.0
    total = plan.total_duration
    seen: set[str] = set()
    try:
        for step in plan.steps:
            if step is plan.steps[-1] and plan.concat_list:
                fsutil.write_text(plan.concat_list_path, plan.concat_list)
            warnings = None
            if log is not None:
                def warnings(text, what=step.description):
                    for line in condense(text, seen=seen):
                        log(f"ffmpeg ({what}): {line}")
            _run_step(step, lambda t: progress and progress(min(1.0, (done + t) / total), step.description),
                      should_cancel, nice, warnings)
            done += step.duration
        if progress:
            progress(1.0, "done")
    except BaseException:
        _silent_remove(plan.output)
        raise
    finally:
        if not keep_temp:
            for p in plan.temp_files:
                _silent_remove(p)
            try:
                os.rmdir(fsutil.os_path(plan.work_dir))
            except OSError:
                pass


def _run_step(step: Step, on_time: Callable[[float], None],
              should_cancel: Callable[[], bool] | None, nice: int = 15,
              on_stderr: Callable[[str], None] | None = None) -> None:
    # stderr goes to a temp file so a chatty ffmpeg can never block on a full pipe
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as err:
        proc = popen_low_priority(step.argv, nice, stdout=subprocess.PIPE, stderr=err,
                                  encoding="utf-8", errors="replace")
        try:
            assert proc.stdout is not None
            for line in proc.stdout:  # -progress key=value lines
                if should_cancel and should_cancel():
                    raise Cancelled()
                if line.startswith("out_time_us="):
                    value = line.split("=", 1)[1].strip()
                    if value.isdigit():
                        on_time(int(value) / 1e6)
            code = proc.wait()
            err.seek(0)
            messages = err.read()
            if code != 0:
                raise RuntimeError(f"ffmpeg failed ({step.description}): {messages.strip()[-2000:]}")
            if on_stderr is not None and messages.strip():
                on_stderr(messages)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdout:
                proc.stdout.close()


def _silent_remove(path: str) -> None:
    try:
        os.remove(fsutil.os_path(path))
    except OSError:
        pass
