"""Minimal H.264 SPS rewriter: set the VUI reorder depth of an encoded piece.

Why: broadcasters (e.g. Das Erste) send no ``bitstream_restriction`` in their
SPS, so decoders estimate the B-frame reorder depth. x264 always declares
``max_num_reorder_frames`` <= 2. After a re-encoded piece the decoder (ffmpeg,
also used by Kodi) therefore works with too small a reorder buffer when the
broadcast stream resumes and drops frames that arrive "too late" (measured: up
to 39 frames at one join). Declaring a sufficient depth in the piece's SPS
avoids that.

Only what x264 produces is supported (no HRD parameters, no scaling matrices);
anything else raises ValueError and the caller falls back.
"""

from __future__ import annotations


# ---------------------------------------------------------------- bit I/O
class BitReader:
    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def u(self, n: int) -> int:
        v = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            v = (v << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return v

    def ue(self) -> int:
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
            if zeros > 31:
                raise ValueError("bad exp-golomb code")
        return (1 << zeros) - 1 + (self.u(zeros) if zeros else 0)

    def se(self) -> int:
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


class BitWriter:
    def __init__(self):
        self.bits: list[int] = []

    def u(self, n: int, v: int):
        self.bits.extend((v >> (n - 1 - i)) & 1 for i in range(n))

    def ue(self, v: int):
        v += 1
        n = v.bit_length()
        self.u(n - 1, 0)
        self.u(n, v)

    def se(self, v: int):
        self.ue(2 * v - 1 if v > 0 else -2 * v)

    def copy(self, r: BitReader, n: int):
        self.u(n, r.u(n)) if n else None

    def bytes(self) -> bytes:
        bits = self.bits + [1]                     # rbsp_stop_one_bit
        bits += [0] * (-len(bits) % 8)
        return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def unescape(nal: bytes) -> bytes:
    out, zeros = bytearray(), 0
    for b in nal:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def escape(rbsp: bytes) -> bytes:
    out, zeros = bytearray(), 0
    for b in rbsp:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


# ---------------------------------------------------------------- SPS
HIGH_PROFILES = {100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135}


def rewrite_sps(nal: bytes, reorder: int) -> bytes:
    """Return SPS NAL (header byte included, escaped) with
    ``max_num_reorder_frames = reorder`` (and a large enough DPB size)."""
    return _transcode(nal, reorder)[0]


def sps_reorder(nal: bytes) -> tuple[int, int] | None:
    """(max_num_reorder_frames, max_dec_frame_buffering) of an SPS, None without
    bitstream restriction."""
    return _transcode(nal, 0)[1]


def _transcode(nal: bytes, reorder: int) -> tuple[bytes, tuple[int, int] | None]:
    if nal[0] & 0x1F != 7:
        raise ValueError("not an SPS")
    r = BitReader(unescape(nal[1:]))
    w = BitWriter()
    profile = r.u(8)
    w.u(8, profile)
    w.copy(r, 16)                                  # constraint flags, level
    w.ue(r.ue())                                   # seq_parameter_set_id
    if profile in HIGH_PROFILES:
        chroma = r.ue()
        w.ue(chroma)
        if chroma == 3:
            w.copy(r, 1)
        w.ue(r.ue())                               # bit_depth_luma_minus8
        w.ue(r.ue())                               # bit_depth_chroma_minus8
        w.copy(r, 1)                               # qpprime_y_zero_transform_bypass
        if r.u(1):
            raise ValueError("scaling matrices not supported")
        w.u(1, 0)
    w.ue(r.ue())                                   # log2_max_frame_num_minus4
    poc_type = r.ue()
    w.ue(poc_type)
    if poc_type == 0:
        w.ue(r.ue())
    elif poc_type == 1:
        w.copy(r, 1)
        w.se(r.se())
        w.se(r.se())
        n = r.ue()
        w.ue(n)
        for _ in range(n):
            w.se(r.se())
    max_refs = r.ue()
    w.ue(max_refs)
    w.copy(r, 1)                                   # gaps_in_frame_num_allowed
    w.ue(r.ue())                                   # pic_width_in_mbs_minus1
    w.ue(r.ue())                                   # pic_height_in_map_units_minus1
    frame_mbs_only = r.u(1)
    w.u(1, frame_mbs_only)
    if not frame_mbs_only:
        w.copy(r, 1)
    w.copy(r, 1)                                   # direct_8x8_inference
    if r.u(1):                                     # frame_cropping
        w.u(1, 1)
        for _ in range(4):
            w.ue(r.ue())
    else:
        w.u(1, 0)
    if not r.u(1):                                 # vui_parameters_present
        raise ValueError("SPS without VUI")
    w.u(1, 1)
    if r.u(1):                                     # aspect_ratio_info
        w.u(1, 1)
        idc = r.u(8)
        w.u(8, idc)
        if idc == 255:
            w.copy(r, 32)
    else:
        w.u(1, 0)
    if r.u(1):                                     # overscan_info
        w.u(1, 1)
        w.copy(r, 1)
    else:
        w.u(1, 0)
    if r.u(1):                                     # video_signal_type
        w.u(1, 1)
        w.copy(r, 4)
        if r.u(1):
            w.u(1, 1)
            w.copy(r, 24)
        else:
            w.u(1, 0)
    else:
        w.u(1, 0)
    if r.u(1):                                     # chroma_loc_info
        w.u(1, 1)
        w.ue(r.ue())
        w.ue(r.ue())
    else:
        w.u(1, 0)
    if r.u(1):                                     # timing_info
        w.u(1, 1)
        w.copy(r, 65)
    else:
        w.u(1, 0)
    if r.u(1) or r.u(1):                           # nal/vcl hrd
        raise ValueError("HRD parameters not supported")
    w.u(2, 0)
    w.copy(r, 1)                                   # pic_struct_present
    old = None
    if r.u(1):                                     # bitstream_restriction
        w.u(1, 1)
        w.copy(r, 1)
        for _ in range(4):
            w.ue(r.ue())
        old_reorder = r.ue()
        dpb = r.ue()
        old = (old_reorder, dpb)
    else:
        w.u(1, 1)
        w.u(1, 1)
        for v in (2, 1, 16, 16):
            w.ue(v)
        dpb = max_refs
    w.ue(reorder)
    w.ue(max(dpb, reorder, max_refs))
    return nal[:1] + escape(w.bytes()), old


def rewrite_stream(data: bytes, reorder: int) -> bytes:
    """Rewrite every SPS in an Annex B byte stream."""
    out, i, n = bytearray(), 0, len(data)
    starts = []
    while True:
        j = data.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        starts.append(j + 3)
        i = j + 3
    for k, s in enumerate(starts):
        e = starts[k + 1] - 3 if k + 1 < len(starts) else n
        while k + 1 < len(starts) and e > s and data[e - 1] == 0:  # 4-byte start code
            e -= 1
        nal = data[s:e]
        out += b"\x00\x00\x00\x01"
        out += rewrite_sps(nal, reorder) if nal and nal[0] & 0x1F == 7 else nal
    return bytes(out)
