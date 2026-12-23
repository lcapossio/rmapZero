# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Reference model of the SpaceWire RMAP protocol (ECSS-E-ST-50-52C).

Pure Python, no simulator dependency: CRC, command/reply packet builders and
parsers, and a behavioural target model that encodes the same documented
behaviour as rtl/rmap_target.v (see docs/rmap_spec.md). The tests compare the
RTL against this model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

PROTOCOL_ID = 0x01

# Status codes.
ST_OK = 0
ST_GENERAL = 1
ST_UNUSED_CMD = 2
ST_BAD_KEY = 3
ST_BAD_DCRC = 4
ST_EARLY_EOP = 5
ST_TOO_MUCH = 6
ST_EEP = 7
ST_VERIFY_OVR = 9
ST_NOT_AUTH = 10
ST_RMW_LEN = 11
ST_BAD_TLA = 12

# Command codes (instruction bits [5:2] = write, verify, reply, increment).
CMD_READ_SINGLE = 0b0010
CMD_READ_INC = 0b0011
CMD_RMW_INC = 0b0111
CMD_WRITE = 0b1000  # OR in the flags below
FLAG_VERIFY = 0b0100
FLAG_REPLY = 0b0010
FLAG_INC = 0b0001

VALID_CODES = {0b0010, 0b0011, 0b0111} | set(range(0b1000, 0b10000))

# Why a packet was discarded without a reply: rmap_target stat_drop_cause
# (TGT_DROP) and rmap_initiator stat_unexpected_cause (INI_DROP); the
# DROP_CAUSE register holds the last of each.
TGT_DROP_HDR_CRC = 1        # header CRC error
TGT_DROP_HDR_EOP = 2        # incomplete header (or empty packet), ended by EOP
TGT_DROP_HDR_EEP = 3        # incomplete header (or empty packet), ended by EEP
TGT_DROP_EEP_POST = 4       # EEP immediately after the header CRC
TGT_DROP_REPLY = 5          # reply packet received by the target
TGT_DROP_PROTOCOL = 6       # protocol identifier is not RMAP
INI_DROP_HDR_CRC = 1        # header CRC error
INI_DROP_HDR_EOP = 2        # incomplete header (or empty packet), ended by EOP
INI_DROP_HDR_EEP = 3        # incomplete header (or empty packet), ended by EEP
INI_DROP_COMMAND = 4        # command received by the initiator
INI_DROP_INVALID = 5        # invalid reply: reserved packet type, or reserved byte not 0
INI_DROP_UNMATCHED = 6      # reply matching no outstanding command
INI_DROP_PROTOCOL = 7       # protocol identifier is not RMAP

EOP = "EOP"
EEP = "EEP"


def crc8(data, crc: int = 0) -> int:
    """RMAP CRC-8: x^8+x^2+x+1, LSB first (reflected 0xE0), init 0."""
    for byte in data:
        c = crc ^ byte
        for _ in range(8):
            c = ((c >> 1) ^ 0xE0) if c & 1 else (c >> 1)
        crc = c
    return crc


# First 16 entries of the ECSS-E-ST-50-52C Annex A lookup table, as quoted by
# independent implementations. Used as an external anchor for crc8().
CRC_TABLE_HEAD = [0x00, 0x91, 0xE3, 0x72, 0x07, 0x96, 0xE4, 0x75,
                  0x0E, 0x9F, 0xED, 0x7C, 0x09, 0x98, 0xEA, 0x7B]


def instruction(code: int, ra_len_words: int, packet_type: int = 0b01) -> int:
    return ((packet_type & 3) << 6) | ((code & 0xF) << 2) | (ra_len_words & 3)


def carries_data(code: int) -> bool:
    """True when a command with this code has a data field."""
    return bool(code & 0b1000) or code == CMD_RMW_INC


@dataclass
class Command:
    code: int
    addr: int = 0
    length: int = 0
    data: bytes = b""
    tla: int = 0xFE
    key: int = 0x00
    ila: int = 0x67
    tid: int = 0x0000
    ext: int = 0x00
    reply_addr: bytes = b""       # padded to a multiple of 4 by build()
    path: bytes = b""             # target SpaceWire address (not in CRC)
    packet_type: int = 0b01

    @property
    def ra_words(self) -> int:
        return (len(self.reply_addr) + 3) // 4

    @property
    def padded_reply_addr(self) -> bytes:
        return bytes(4 * self.ra_words - len(self.reply_addr)) + self.reply_addr

    @property
    def instr(self) -> int:
        return instruction(self.code, self.ra_words, self.packet_type)

    def header(self) -> bytes:
        """Header from TLA up to and including the header CRC."""
        h = bytes([self.tla, PROTOCOL_ID, self.instr, self.key])
        h += self.padded_reply_addr
        h += bytes([self.ila, (self.tid >> 8) & 0xFF, self.tid & 0xFF, self.ext])
        h += self.addr.to_bytes(4, "big") + self.length.to_bytes(3, "big")
        return h + bytes([crc8(h)])

    def build(self) -> bytes:
        """Full command packet body (path + header + data + data CRC)."""
        pkt = self.path + self.header()
        if carries_data(self.code):
            pkt += self.data + bytes([crc8(self.data)])
        return pkt


def parse_command(pkt: bytes, path: bytes = b"") -> Command:
    """Command fields of a well-formed command packet (from the TLA on)."""
    instr = pkt[2]
    ra_bytes = 4 * (instr & 3)
    rest = pkt[4 + ra_bytes:]
    length = int.from_bytes(rest[8:11], "big")
    code = (instr >> 2) & 0xF
    return Command(code=code, tla=pkt[0], key=pkt[3],
                   reply_addr=pkt[4:4 + ra_bytes], ila=rest[0],
                   tid=int.from_bytes(rest[1:3], "big"), ext=rest[3],
                   addr=int.from_bytes(rest[4:8], "big"), length=length,
                   data=rest[12:12 + length] if carries_data(code) else b"",
                   path=path, packet_type=instr >> 6)


def strip_reply_address(ra: bytes) -> bytes:
    """Reply SpaceWire address: leading 0x00 bytes are removed, but a
    non-empty all-zero field gives a single 0x00 (ECSS 5.1.6d)."""
    i = 0
    while i < len(ra) and ra[i] == 0:
        i += 1
    if ra and i == len(ra):
        return b"\x00"
    return ra[i:]


def build_reply(cmd: Command, status: int, data: bytes = b"",
                with_path: bool = True) -> bytes:
    """Reply the target sends for cmd (reply path + header + data).

    with_path=False gives the reply as delivered to the initiator after the
    routers have consumed the reply SpaceWire address."""
    write_reply = bool(cmd.code & 0b1000)
    instr = cmd.instr & 0x3F
    h = bytes([cmd.ila, PROTOCOL_ID, instr, status, cmd.tla,
               (cmd.tid >> 8) & 0xFF, cmd.tid & 0xFF])
    if not write_reply:
        h += bytes([0x00]) + len(data).to_bytes(3, "big")
    h += bytes([crc8(h)])
    pkt = (strip_reply_address(cmd.padded_reply_addr) if with_path else b"") + h
    if not write_reply:
        pkt += data + bytes([crc8(data)])
    return pkt


@dataclass
class Reply:
    ila: int
    instr: int
    status: int
    tla: int
    tid: int
    length: int | None = None
    data: bytes = b""
    header_crc_ok: bool = True
    data_crc_ok: bool = True
    reserved_ok: bool = True      # read / RMW reply: reserved header byte is 0


def parse_reply(pkt: bytes) -> Reply:
    """Parse a reply that starts at the initiator logical address."""
    ila, pid, instr, status, tla, tidh, tidl = pkt[:7]
    assert pid == PROTOCOL_ID
    write_reply = bool(instr & 0x20)
    if write_reply:
        assert len(pkt) == 8, f"write reply length {len(pkt)}"
        return Reply(ila, instr, status, tla, (tidh << 8) | tidl,
                     header_crc_ok=crc8(pkt[:8]) == 0)
    length = int.from_bytes(pkt[8:11], "big")
    data = pkt[12:12 + length]
    return Reply(ila, instr, status, tla, (tidh << 8) | tidl, length, data,
                 header_crc_ok=crc8(pkt[:12]) == 0,
                 data_crc_ok=crc8(pkt[12:]) == 0 and len(pkt) == 13 + length,
                 reserved_ok=pkt[7] == 0)


def reply_header_ok(rep: Reply) -> bool:
    """An initiator accepts the reply header: good CRC, reply packet type
    with the reserved bit clear, reserved byte zero (5.4.3.11, 5.5.3.12)."""
    return rep.header_crc_ok and (rep.instr >> 6) == 0b00 and rep.reserved_ok


# ---------------------------------------------------------------------------
# Behavioural target model
# ---------------------------------------------------------------------------

@dataclass
class TargetConfig:
    tla: int = 0xFE
    key: int = 0x00
    addr_width: int = 32
    verify_bytes: int = 8
    mem_burst: int = 1            # words; 1: AXI4-Lite


@dataclass
class TargetResult:
    reply: bytes | None           # None: no reply packet
    status: int | None            # None: packet dropped silently
    reply_eep: bool = False       # reply terminated with EEP
    drop_cause: int = 0           # TGT_DROP_* when status is None


@dataclass
class Memory:
    """Byte-addressed sparse memory with optional error word addresses
    (error_words: every access fails; write_error_words: writes only)."""
    data: dict = field(default_factory=dict)
    error_words: set = field(default_factory=set)
    write_error_words: set = field(default_factory=set)
    fill: int = 0x00

    def read(self, a: int) -> int:
        return self.data.get(a, self.fill)

    def write(self, a: int, v: int) -> None:
        self.data[a] = v & 0xFF

    def word_err(self, a: int, write: bool = False) -> bool:
        return (a & ~3) in self.error_words or (write and (a & ~3) in self.write_error_words)


def byte_addresses(base: int, n: int, inc: bool):
    """Byte addresses touched by an access (non-incrementing walks lanes)."""
    out = []
    for i in range(n):
        out.append(base + i if inc else (base & ~3) | ((base + i) & 3))
    return out


class TargetModel:
    """Reference model of rtl/rmap_target.v behaviour."""

    def __init__(self, cfg: TargetConfig, mem: Memory, auth=None):
        self.cfg = cfg
        self.mem = mem
        self.auth = auth or (lambda instr, ext, addr, length: True)

    def execute(self, body: bytes, end: str = EOP) -> TargetResult:
        """Process one received packet (body excludes the end marker)."""
        # --- header ---
        def drop(cause):
            return TargetResult(None, None, drop_cause=cause)

        short = TGT_DROP_HDR_EEP if end == EEP else TGT_DROP_HDR_EOP
        if len(body) >= 2 and body[1] != PROTOCOL_ID:
            return drop(TGT_DROP_PROTOCOL)
        if len(body) < 3:
            return drop(short)
        instr = body[2]
        if (instr >> 6) == 0b00:
            return drop(TGT_DROP_REPLY)
        ra_bytes = 4 * (instr & 3)
        hlen = 16 + ra_bytes
        if len(body) < hlen:
            return drop(short)                    # truncated header
        hdr = body[:hlen]
        if crc8(hdr) != 0:
            return drop(TGT_DROP_HDR_CRC)
        tla, _, _, key = hdr[:4]
        ra = hdr[4:4 + ra_bytes]
        rest = hdr[4 + ra_bytes:]
        ila, tidh, tidl, ext = rest[:4]
        addr = int.from_bytes(rest[4:8], "big")
        length = int.from_bytes(rest[8:11], "big")
        code = (instr >> 2) & 0xF
        cmd = Command(code=code, addr=addr, length=length, tla=tla, key=key,
                      ila=ila, tid=(tidh << 8) | tidl, ext=ext, reply_addr=ra,
                      packet_type=instr >> 6)
        write = bool(code & 8)
        verify = bool(code & 4)
        reply = bool(code & 2)
        inc = bool(code & 1)
        rmw = code == CMD_RMW_INC
        read = (code >> 1) == 0b001
        nbytes = length // 2 if rmw else length
        full = (ext << 32) | addr
        limit = 1 << self.cfg.addr_width
        payload = body[hlen:]

        # EEP straight after the header CRC: discard, no reply (5.3.3.4.3,
        # 5.4.3.4.3, 5.5.3.4.3).
        if not payload and end == EEP:
            return drop(TGT_DROP_EEP_POST)

        # RMW authorisation (TLA, key, range, user) only follows data
        # verification (5.5.3.4.15).
        defer = rmw and (instr >> 6) == 0b01

        def auth_status():
            if tla != self.cfg.tla:
                return ST_BAD_TLA
            if key != self.cfg.key:
                return ST_BAD_KEY
            if full >= limit or (inc and full + nbytes > limit):
                return ST_NOT_AUTH
            if not self.auth(instr, ext, addr, length):
                return ST_NOT_AUTH
            return ST_OK

        # --- header checks, in documented precedence: the instruction
        # (5.x.3.4) before the TLA and key (5.x.3.5) ---
        status = ST_OK
        if (instr >> 6) != 0b01 or code not in VALID_CODES:
            status = ST_UNUSED_CMD
        elif not defer and tla != self.cfg.tla:
            status = ST_BAD_TLA
        elif not defer and key != self.cfg.key:
            status = ST_BAD_KEY
        elif rmw and length not in (0, 2, 4, 6, 8):
            status = ST_RMW_LEN
        elif write and verify and length > self.cfg.verify_bytes:
            status = ST_VERIFY_OVR
        elif not defer:
            status = auth_status()

        stream = write and not verify
        written = []                               # streamed byte writes

        if status == ST_OK:
            if read:
                if payload:
                    status = ST_TOO_MUCH
            else:
                # data + data CRC + EOP
                if len(payload) < length:
                    status = ST_EEP if end == EEP else ST_EARLY_EOP
                    if stream:
                        written = self._stream_prefix(cmd, inc, payload)
                elif len(payload) == length:
                    status = ST_EEP if end == EEP else ST_EARLY_EOP
                    if stream:
                        written = self._stream_prefix(cmd, inc, payload)
                elif len(payload) > length + 1:
                    status = ST_TOO_MUCH
                    if stream:
                        written = self._stream_prefix(cmd, inc, payload[:length])
                else:
                    data = payload[:length]
                    if stream:
                        written = self._stream_prefix(cmd, inc, data)
                    if end == EEP:
                        status = ST_EEP
                    elif crc8(payload) != 0:
                        status = ST_BAD_DCRC
            if defer and status == ST_OK:
                status = auth_status()

        # Streamed writes happen regardless of the later status, word by
        # word; a memory error stops further writes, with bursts (incrementing
        # accesses, aligned to mem_burst words) after the rest of its burst.
        mem_fail = False
        burst_bytes = 4 * (self.cfg.mem_burst if inc else 1)
        fail_burst = None
        for word in written:
            burst = word[0][0] // burst_bytes
            if mem_fail and (not inc or burst != fail_burst):
                break
            if self.mem.word_err(word[0][0], write=True):
                mem_fail = True
                fail_burst = burst
                continue
            for a, v in word:
                self.mem.write(a, v)
        if status == ST_OK and mem_fail:
            status = ST_GENERAL

        out_data = b""
        reply_eep = False
        if status == ST_OK and not stream and (write or rmw) and nbytes:
            data = payload[:length]
            addrs = byte_addresses(full, nbytes, inc)
            if rmw:
                old = bytearray()
                for word in self._group_words(addrs):
                    # The word is read, then written back merged.
                    if self.mem.word_err(word[0][1]) or self.mem.word_err(word[0][1], write=True):
                        status = ST_GENERAL
                        break
                    for i, a in word:
                        o = self.mem.read(a)
                        old.append(o)
                        d, m = data[i], data[nbytes + i]
                        self.mem.write(a, (d & m) | (o & ~m))
                out_data = bytes(old) if status == ST_OK else b""
            else:
                for word in self._group_words(addrs):
                    if self.mem.word_err(word[0][1], write=True):
                        status = ST_GENERAL
                        break
                    for i, a in word:
                        self.mem.write(a, data[i])
        elif status == ST_OK and read and nbytes:
            addrs = byte_addresses(full, nbytes, inc)
            words = self._group_words(addrs)
            if self.mem.word_err(words[0][0][1]):
                status = ST_GENERAL
            else:
                buf = bytearray()
                for word in words:
                    if self.mem.word_err(word[0][1]):
                        reply_eep = True
                        break
                    buf += bytes(self.mem.read(a) for _, a in word)
                out_data = bytes(buf)

        if not reply:
            return TargetResult(None, status)
        if reply_eep:
            # Header (status 0, full length) and partial data, then EEP.
            pkt = build_reply(cmd, ST_OK, bytes(nbytes))
            hdr_end = len(strip_reply_address(cmd.padded_reply_addr)) + 12
            return TargetResult(pkt[:hdr_end] + out_data, ST_GENERAL, True)
        return TargetResult(build_reply(cmd, status, out_data), status)

    @staticmethod
    def _group_words(addrs):
        """Split a byte-address sequence into per-access word groups of
        (position, address); a group ends after lane 3 or at the end."""
        groups = []
        for i, a in enumerate(addrs):
            if groups and (groups[-1][-1][1] & 3) != 3:
                groups[-1].append((i, a))
            else:
                groups.append([(i, a)])
        return groups

    def _stream_prefix(self, cmd, inc, data):
        """Word writes performed while streaming data (complete words, plus
        the final word when the last data byte arrived)."""
        addrs = byte_addresses((cmd.ext << 32) | cmd.addr, len(data), inc)
        writes = []
        for g in self._group_words(addrs):
            last_pos, last_addr = g[-1]
            if (last_addr & 3) == 3 or last_pos == cmd.length - 1:
                writes.append([(a, data[i]) for i, a in g])
        return writes
