"""Unit tests for smart-cut planning and the H.264 SPS rewriter (no ffmpeg needed)."""

import unittest

import helpers  # noqa: F401
from tvcutter.h264sps import BitWriter, escape, rewrite_sps, rewrite_stream, sps_reorder, unescape
from tvcutter.smartcut import Packet, plan_part, reorder_depth, start_ok_from_trace

TPF, P0 = 3600, 13651   # 25 fps, first pts


def fp(f):
    return P0 + f * TPF


def pf(p):
    return round((p - P0) / TPF)


def gop_packets(key, before_b=0, after_b=0):
    """Packets in decode order around keyframe *key*:
    ... P(key-1-before_b..) B..   I(key)  [B(key-after_b)..B(key-1)]  P(key+3) B B ..."""
    pk = []
    d = fp(key) - 10 * TPF
    def add(frame, k=False):
        nonlocal d
        pk.append(Packet(fp(frame), d, k))
        d += TPF
    add(key - 1 - after_b)            # P before
    add(key - 3 - after_b)            # B
    add(key - 2 - after_b)            # B
    add(key, True)                    # I
    for b in range(after_b, 0, -1):  # open GOP: B-frames shown before the I, sent after it
        add(key - b)
    add(key + 3)
    add(key + 1)
    add(key + 2)
    return pk


class PlanPart(unittest.TestCase):
    def test_head_middle_tail_closed_gop(self):
        plan = plan_part(100, 300, 10000, [76, 112, 148, 284, 320], gop_packets(284), fp, pf)
        self.assertEqual((plan.head, plan.middle, plan.tail), ((100, 112), (112, 284), (284, 300)))
        self.assertEqual(plan.drop_before_pts, fp(112))
        self.assertEqual(plan.drop_from_dts, gop_packets(284)[3].dts)  # the I-frame of 284

    def test_open_gop_at_end_moves_tail_start(self):
        """Two B-frames shown before keyframe 284 are transmitted after it -> tail from 282."""
        plan = plan_part(100, 300, 10000, [76, 112, 284, 320], gop_packets(284, after_b=2), fp, pf)
        self.assertEqual(plan.middle, (112, 282))
        self.assertEqual(plan.tail, (282, 300))

    def test_starts_on_keyframe_no_head(self):
        plan = plan_part(112, 300, 10000, [112, 284], gop_packets(284), fp, pf)
        self.assertIsNone(plan.head)
        self.assertEqual(plan.middle[0], 112)

    def test_no_keyframe_inside_reencodes_everything(self):
        plan = plan_part(113, 140, 10000, [112, 148], [], fp, pf)
        self.assertEqual((plan.head, plan.middle, plan.tail), ((113, 140), None, None))

    def test_unsuitable_keyframe_skipped(self):
        plan = plan_part(100, 300, 10000, [112, 148, 284], gop_packets(284), fp, pf, start_ok=lambda k: k != 112)
        self.assertEqual((plan.head, plan.middle), ((100, 148), (148, 284)))

    def test_keyframe_at_start_always_allowed(self):
        plan = plan_part(112, 300, 10000, [112, 284], gop_packets(284), fp, pf, start_ok=lambda k: False)
        self.assertEqual((plan.head, plan.middle), (None, (112, 284)))

    def test_until_end_of_file(self):
        plan = plan_part(100, 10000, 10000, [76, 112, 9990], [], fp, pf)
        self.assertEqual((plan.head, plan.middle, plan.tail), ((100, 112), (112, 10000), None))
        self.assertIsNone(plan.drop_from_dts)

    def test_end_exactly_on_keyframe(self):
        plan = plan_part(100, 284, 10000, [112, 284], gop_packets(284), fp, pf)
        self.assertEqual(plan.middle, (112, 284))
        self.assertIsNone(plan.tail)


class PlanOffGrid(unittest.TestCase):
    def test_timestamps_off_the_frame_grid(self):
        """pts ~80 ticks off the grid (re-muxed file): the end keyframe is still found."""
        pk = [Packet(p.pts + 79, p.dts + 79, p.key) for p in gop_packets(100, after_b=2)]
        part = plan_part(10, 103, 1000, [0, 50, 100], pk, fp, pf)
        self.assertEqual(part.middle, (50, 98))
        self.assertEqual(part.drop_from_dts, next(p.dts for p in pk if p.key))


class Reorder(unittest.TestCase):
    def test_depth(self):
        # display 0 4 2 1 3 (B-pyramid): frame 1 waits for 4 and 2 -> depth 2
        pk = [Packet(fp(f), 0, False) for f in (0, 4, 2, 1, 3, 8, 6, 5, 7)]
        self.assertEqual(reorder_depth(pk), 2)
        self.assertEqual(reorder_depth([Packet(fp(f), 0, False) for f in range(5)]), 0)


def x264_like_sps(reorder=2, dpb=4, restriction=True):
    """SPS as x264 writes it for 1280x720 High@4.0 (structure, not bit-exact)."""
    w = BitWriter()
    w.u(8, 100); w.u(8, 0); w.u(8, 40)           # profile, constraints, level
    w.ue(0)                                       # sps id
    w.ue(1); w.ue(0); w.ue(0); w.u(1, 0); w.u(1, 0)   # chroma 4:2:0, 8 bit, no scaling
    w.ue(5)                                       # log2_max_frame_num_minus4
    w.ue(0); w.ue(2)                              # poc type 0, log2_max_poc_lsb_minus4
    w.ue(4); w.u(1, 0)                            # max refs, gaps
    w.ue(79); w.ue(44)                            # 1280x720 in MBs
    w.u(1, 1); w.u(1, 1); w.u(1, 0)               # frame_mbs_only, direct8x8, no cropping
    w.u(1, 1)                                     # VUI
    w.u(1, 1); w.u(8, 1)                          # aspect 1:1
    w.u(1, 0)                                     # overscan
    w.u(1, 1); w.u(3, 5); w.u(1, 0); w.u(1, 1); w.u(24, 0x010101)   # video signal + colour
    w.u(1, 0)                                     # chroma loc
    w.u(1, 1); w.u(32, 1); w.u(32, 100); w.u(1, 1)   # timing 50 fps
    w.u(1, 0); w.u(1, 0)                          # no HRD
    w.u(1, 0)                                     # pic_struct_present
    w.u(1, 1 if restriction else 0)
    if restriction:
        w.u(1, 1); w.ue(0); w.ue(0); w.ue(16); w.ue(16); w.ue(reorder); w.ue(dpb)
    return bytes([0x67]) + escape(w.bytes())


class SpsRewrite(unittest.TestCase):
    def test_reorder_rewritten(self):
        sps = x264_like_sps(reorder=2, dpb=4)
        self.assertEqual(sps_reorder(sps), (2, 4))
        new = rewrite_sps(sps, 4)
        self.assertEqual(sps_reorder(new), (4, 4))

    def test_dpb_grows_with_reorder(self):
        self.assertEqual(sps_reorder(rewrite_sps(x264_like_sps(2, 4), 6)), (6, 6))

    def test_restriction_added_when_missing(self):
        sps = x264_like_sps(restriction=False)
        self.assertIsNone(sps_reorder(sps))
        self.assertEqual(sps_reorder(rewrite_sps(sps, 4))[0], 4)

    def test_escaping_roundtrip(self):
        data = bytes([0, 0, 0, 0, 0, 1, 0, 0, 2, 0, 0, 3])
        self.assertEqual(unescape(escape(data)), data)
        self.assertNotIn(b"\x00\x00\x01", escape(data))

    def test_stream_only_sps_changed(self):
        sps = x264_like_sps(2, 4)
        pps, idr = bytes([0x68, 0xEB, 0xE3, 0xCB, 0x22, 0xC0]), bytes([0x65, 0x88, 0x84, 0x00, 0x33])
        stream = b"".join(b"\x00\x00\x00\x01" + n for n in (sps, pps, idr))
        out = rewrite_stream(stream, 4)
        nals = [n for n in out.split(b"\x00\x00\x00\x01") if n]
        self.assertEqual(sps_reorder(nals[0]), (4, 4))
        self.assertEqual(nals[1:], [pps, idr])

    def test_not_an_sps(self):
        with self.assertRaises(ValueError):
            rewrite_sps(bytes([0x68, 0x00]), 4)


if __name__ == "__main__":
    unittest.main()


def trace(*fields):
    """ffmpeg trace_headers lines: (name, value) -> '[trace_headers @ 0x1] 24   name   0101 = 5'."""
    return "\n".join(f"[trace_headers @ 0x55] 24          {n}                    {v:b} = {v}" for n, v in fields)


class StartAfterHead(unittest.TestCase):
    """Can the H.264 copy start at this keyframe after a re-encoded head? (measured cases)"""
    SPS = (("pic_order_cnt_type", 0), ("log2_max_pic_order_cnt_lsb_minus4", 4))      # MaxPocLsb 256

    def test_idr_always_usable(self):
        """IDR slices reset the POC (lsb 0) - x264 and IDR-only broadcasters."""
        ok, what = start_ok_from_trace(trace(*self.SPS, ("nal_unit_type", 5), ("idr_pic_id", 1),
                                             ("pic_order_cnt_lsb", 0)))
        self.assertEqual((ok, what), (True, "IDR"))

    def test_non_idr_lower_half_usable(self):
        self.assertEqual(start_ok_from_trace(trace(*self.SPS, ("nal_unit_type", 1), ("pic_order_cnt_lsb", 100))),
                         (True, "POC lsb 100 of 256"))

    def test_non_idr_upper_half_skipped(self):
        """Das Erste, lsb 188 of 256: the decoder sorted the I-frame before the head's IDR."""
        self.assertEqual(start_ok_from_trace(trace(*self.SPS, ("nal_unit_type", 1), ("pic_order_cnt_lsb", 188))),
                         (False, "POC lsb 188 of 256"))

    def test_non_idr_lsb_zero_skipped(self):
        self.assertFalse(start_ok_from_trace(trace(*self.SPS, ("nal_unit_type", 1), ("pic_order_cnt_lsb", 0)))[0])

    def test_poc_type_without_lsb(self):
        self.assertEqual(start_ok_from_trace(trace(("pic_order_cnt_type", 2), ("nal_unit_type", 1))),
                         (True, "POC type 2"))

    def test_unknown_tries_anyway(self):
        self.assertEqual(start_ok_from_trace(""), (True, "POC lsb ?"))
