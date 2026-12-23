# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb regression for rtl/rmap_target.v against the Python model."""

from __future__ import annotations

import json
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.queue import Queue
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

import ecss_vectors as ev
import rmap_model as rm
from rmap_model import EEP, EOP, Command, Memory, TargetConfig, TargetModel
from sim_models import NCharSink, NCharSource, aligned_bursts, heartbeat, target_memory

TLA = 0xFE
KEY = 0x20
S_TX_DATA, S_TX_EOP = 16, 18               # rmap_target states
PARAMS = json.loads(os.environ.get("RMAP_PARAMS", "{}"))


class Env:
    def __init__(self, dut, idle_prob=0.0, ready_prob=1.0, mem_delay=0.0,
                 seed=1, auth=None, key=KEY):
        self.dut = dut
        self.clk = dut.clk
        self.cfg = TargetConfig(tla=TLA, key=key,
                                addr_width=int(dut.ADDR_WIDTH.value),
                                verify_bytes=int(dut.VERIFY_BYTES.value),
                                mem_burst=int(dut.MEM_BURST.value))
        self.mem_dut = Memory()
        self.mem_ref = Memory()
        self.auth = auth or (lambda instr, ext, addr, length: True)
        self.model = TargetModel(self.cfg, self.mem_ref, self.auth)
        self.src = NCharSource(dut, "s_axis", self.clk, idle_prob, seed)
        self.sink = NCharSink(dut, "m_axis", self.clk, ready_prob, seed + 1)
        self.axil = target_memory(dut, self.clk, self.mem_dut, mem_delay, seed + 2)
        self.events: Queue = Queue()
        self.auth_log = []              # header fields seen on each auth_req
        self.markers = 0                # end-of-packet markers accepted

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(dut, 500.0, "rmap_target"))
        dut.cfg_tla.value = TLA
        dut.cfg_key.value = self.cfg.key
        dut.auth_ack.value = 0
        dut.auth_ok.value = 0
        dut.rst.value = 1
        await ClockCycles(self.clk, 5)
        dut.rst.value = 0
        cocotb.start_soon(self._auth_responder())
        cocotb.start_soon(self._stat_monitor())
        await ClockCycles(self.clk, 2)

    async def _auth_responder(self):
        dut = self.dut
        while True:
            await RisingEdge(self.clk)
            dut.auth_ack.value = 0
            if dut.auth_req.value == 1:
                self.auth_log.append(dict(
                    tla=int(dut.auth_tla.value), instr=int(dut.auth_instr.value),
                    key=int(dut.auth_key.value), ila=int(dut.auth_ila.value),
                    tid=int(dut.auth_tid.value), ext=int(dut.auth_ext_addr.value),
                    addr=int(dut.auth_addr.value), len=int(dut.auth_len.value),
                    markers=self.markers))
                ok = self.auth(int(dut.auth_instr.value),
                               int(dut.auth_ext_addr.value),
                               int(dut.auth_addr.value),
                               int(dut.auth_len.value))
                dut.auth_ok.value = int(ok)
                dut.auth_ack.value = 1
                await RisingEdge(self.clk)
                dut.auth_ack.value = 0

    async def _stat_monitor(self):
        dut = self.dut
        while True:
            await RisingEdge(self.clk)
            if dut.stat_done.value == 1:
                self.events.put_nowait(("done", int(dut.stat_status.value)))
            if dut.stat_drop.value == 1:
                self.events.put_nowait(("drop", int(dut.stat_drop_cause.value)))
            if (dut.s_axis_tvalid.value == 1 and dut.s_axis_tready.value == 1 and
                    dut.s_axis_tlast.value == 1):
                self.markers += 1

    async def next_event(self, timeout=50000):
        for _ in range(timeout):
            if not self.events.empty():
                return self.events.get_nowait()
            await RisingEdge(self.clk)
        raise AssertionError("timeout waiting for target status event")

    def set_error_words(self, words, write_only=()):
        self.mem_dut.error_words = set(words)
        self.mem_ref.error_words = set(words)
        self.mem_dut.write_error_words = set(write_only)
        self.mem_ref.write_error_words = set(write_only)

    def preload(self, base, data):
        for i, b in enumerate(data):
            self.mem_dut.write(base + i, b)
            self.mem_ref.write(base + i, b)

    async def transact(self, body: bytes, end=EOP, what="", timeout=50000):
        """Send one packet and check reply/status/memory against the model."""
        exp = self.model.execute(body, end)
        self.src.send(body, end)
        ev = await self.next_event(timeout)
        if exp.status is None:
            assert ev == ("drop", exp.drop_cause), \
                f"{what}: expected drop cause {exp.drop_cause}, got {ev}"
        else:
            assert ev == ("done", exp.status), \
                f"{what}: expected status {exp.status}, got {ev}"
        if exp.reply is not None:
            got, got_end = await self.sink.recv()
            assert got == exp.reply, \
                f"{what}: reply mismatch\n got {got.hex()}\n exp {exp.reply.hex()}"
            assert got_end == (EEP if exp.reply_eep else EOP), \
                f"{what}: reply end {got_end}"
        await ClockCycles(self.clk, 3)
        assert self.sink.empty(), f"{what}: unexpected extra reply"
        if self.mem_dut.data != self.mem_ref.data:
            keys = sorted(set(self.mem_dut.data) | set(self.mem_ref.data))
            diff = [(hex(k), self.mem_dut.data.get(k), self.mem_ref.data.get(k))
                    for k in keys if self.mem_dut.data.get(k) != self.mem_ref.data.get(k)]
            raise AssertionError(f"{what}: memory mismatch (addr, dut, ref): {diff[:16]}")
        return exp


def cmd(code, **kw):
    kw.setdefault("tla", TLA)
    kw.setdefault("key", KEY)
    return Command(code=code, **kw)


async def wait_state(clk, sig, value, what, timeout=10000):
    """Wait (sampling at falling edges) until FSM state sig equals value."""
    for _ in range(timeout):
        await FallingEdge(clk)
        if int(sig.value) == value:
            return
    raise AssertionError(f"timeout waiting for {what}")


WR = rm.CMD_WRITE
V, R, I = rm.FLAG_VERIFY, rm.FLAG_REPLY, rm.FLAG_INC


@cocotb.test()
async def write_then_read_all_alignments(dut):
    """Incrementing write+reply then read back, every alignment, 0..19 B."""
    env = Env(dut)
    await env.start()
    rng = random.Random(10)
    tid = 0
    for align in range(4):
        for length in range(0, 20):
            addr = 0x1000 + 0x40 * length + align
            data = bytes(rng.randrange(256) for _ in range(length))
            tid += 1
            c = cmd(WR | R | I, addr=addr, length=length, data=data, tid=tid)
            await env.transact(c.build(), what=f"write a{align} n{length}")
            tid += 1
            c = cmd(rm.CMD_READ_INC, addr=addr, length=length, tid=tid)
            exp = await env.transact(c.build(), what=f"read a{align} n{length}")
            assert rm.parse_reply(exp.reply).data == data


@cocotb.test()
async def ecss_annex_a4_vectors(dut):
    """The literal ECSS-E-ST-50-52C Annex A.4 commands give its replies."""
    assert ev.A4_TLA == TLA
    env = Env(dut, key=ev.A4_KEY)
    await env.start()
    for pair in ev.A4_PAIRS:
        exp = await env.transact(pair.command, what=pair.name)
        assert exp.reply == pair.reply, pair.name     # DUT == model == standard
    base = ev.A4_MEM_BASE
    for i, b in enumerate(ev.A4_DATA0 + ev.A4_DATA1):
        assert env.mem_dut.read(base + i) == b


@cocotb.test()
async def command_variants(dut):
    """Single-address, verified, no-reply, RMW and reply-address forms."""
    env = Env(dut)
    await env.start()
    env.preload(0x2000, bytes(range(0x40, 0x80)))
    cases = [
        ("write noinc 9B", cmd(WR | R, addr=0x2010, length=9, data=bytes(range(1, 10)))),
        ("write noinc unaligned", cmd(WR | R, addr=0x2021, length=6, data=bytes(range(9, 15)))),
        ("read noinc 10B", cmd(rm.CMD_READ_SINGLE, addr=0x2010, length=10)),
        ("read noinc unaligned", cmd(rm.CMD_READ_SINGLE, addr=0x2023, length=5)),
        ("write no reply", cmd(WR | I, addr=0x2030, length=5, data=b"\x11\x22\x33\x44\x55")),
        ("verified write 8B", cmd(WR | V | R | I, addr=0x2003, length=8, data=bytes(range(0xA0, 0xA8)))),
        ("verified write 1B no reply", cmd(WR | V | I, addr=0x2002, length=1, data=b"\x5A")),
        ("verified noinc", cmd(WR | V | R, addr=0x2008, length=6, data=bytes(range(0xC0, 0xC6)))),
        ("verified len 0", cmd(WR | V | R | I, addr=0x2008, length=0)),
        ("write len 0", cmd(WR | R | I, addr=0x2008, length=0)),
        ("read len 0", cmd(rm.CMD_READ_INC, addr=0x2008, length=0)),
        ("rmw 4B aligned", cmd(rm.CMD_RMW_INC, addr=0x2004, length=8,
                               data=bytes([0xFF, 0x00, 0xF0, 0x0F, 0xFF, 0xFF, 0xF0, 0x0F]))),
        ("rmw 2B unaligned spanning", cmd(rm.CMD_RMW_INC, addr=0x2007, length=4,
                                          data=bytes([0x12, 0x34, 0xF0, 0xFF]))),
        ("rmw 3B", cmd(rm.CMD_RMW_INC, addr=0x2011, length=6,
                       data=bytes([1, 2, 3, 0x80, 0x01, 0xFF]))),
        ("rmw len 0", cmd(rm.CMD_RMW_INC, addr=0x2011, length=0)),
        ("reply addr 4 no strip", cmd(rm.CMD_READ_INC, addr=0x2000, length=4,
                                      reply_addr=bytes([1, 2, 3, 4]))),
        ("reply addr strip 3", cmd(rm.CMD_READ_INC, addr=0x2000, length=4,
                                   reply_addr=bytes([0, 0, 0, 7]))),
        ("reply addr 8 inner zero", cmd(WR | R | I, addr=0x2040, length=2, data=b"\x01\x02",
                                        reply_addr=bytes([0, 0, 5, 0, 6, 0, 0, 9]))),
        ("reply addr 12 all zero", cmd(rm.CMD_READ_INC, addr=0x2000, length=3,
                                       reply_addr=bytes(12))),
        ("reply addr 4 all zero", cmd(WR | R | I, addr=0x2040, length=1, data=b"\x07",
                                      reply_addr=bytes(4))),
        ("reply addr 12 full", cmd(rm.CMD_READ_INC, addr=0x2000, length=3,
                                   reply_addr=bytes(range(1, 13)))),
        ("ext address", cmd(rm.CMD_READ_INC, addr=0x2000, ext=0x00, length=2)),
    ]
    for i, (name, c) in enumerate(cases):
        c.tid = 0x100 + i
        await env.transact(c.build(), what=name)


@cocotb.test()
async def protocol_errors(dut):
    """Every target status code and every silent-discard case."""
    env = Env(dut)
    await env.start()
    good = cmd(WR | R | I, addr=0x3000, length=4, data=b"\xDE\xAD\xBE\xEF", tid=7)
    gb = good.build()
    rd = cmd(rm.CMD_READ_INC, addr=0x3000, length=4, tid=8)
    rb = rd.build()
    hl = len(good.header())
    rmw_data = b"\x12\x34\xFF\x0F"

    def rmw(**kw):
        return cmd(rm.CMD_RMW_INC, addr=0x3000, length=4, data=rmw_data, **kw).build()

    def bad_dcrc(b):
        return b[:-1] + bytes([b[-1] ^ 0x01])

    cases = [
        ("bad TLA", cmd(WR | R | I, tla=0x55, addr=0x3000, length=1, data=b"\x01").build(), EOP),
        ("bad TLA no reply", cmd(WR | I, tla=0x55, addr=0x3000, length=1, data=b"\x01").build(), EOP),
        ("invalid code 0000", cmd(0b0000, addr=0x3000).build(), EOP),
        ("invalid code 0110 (reply bit)", cmd(0b0110, addr=0x3000, length=4).build(), EOP),
        ("invalid code 0101", cmd(0b0101, addr=0x3000, length=4).build(), EOP),
        ("reserved packet type 10", cmd(rm.CMD_READ_INC, addr=0x3000, length=4,
                                        packet_type=0b10).build(), EOP),
        ("reserved packet type 11 write", cmd(WR | R | I, addr=0x3000, length=1, data=b"\x01",
                                              packet_type=0b11).build(), EOP),
        ("bad key", cmd(WR | R | I, key=0x21, addr=0x3000, length=2, data=b"\x01\x02").build(), EOP),
        ("bad key read", cmd(rm.CMD_READ_INC, key=0x00, addr=0x3000, length=2).build(), EOP),
        ("rmw len 3", cmd(rm.CMD_RMW_INC, addr=0x3000, length=3, data=b"\x01\x02\x03").build(), EOP),
        ("rmw len 10", cmd(rm.CMD_RMW_INC, addr=0x3000, length=10, data=bytes(10)).build(), EOP),
        ("verify overrun", cmd(WR | V | R | I, addr=0x3000, length=9, data=bytes(9)).build(), EOP),
        ("address beyond ADDR_WIDTH", cmd(rm.CMD_READ_INC, ext=0x01, addr=0, length=4).build(), EOP),
        ("address wraps ADDR_WIDTH", cmd(WR | R | I, addr=0xFFFFFFFE, length=4, data=bytes(4)).build(), EOP),
        ("noinc at top ok", cmd(rm.CMD_READ_SINGLE, addr=0xFFFFFFFC, length=8).build(), EOP),
        ("bad data CRC", gb[:-1] + bytes([gb[-1] ^ 0x01]), EOP),
        ("early EOP in data", gb[:hl + 2], EOP),
        ("early EOP before data CRC", gb[:-1], EOP),
        ("EEP in data", gb[:hl + 2], EEP),
        ("EEP after data CRC", gb, EEP),
        ("too much data", gb + b"\x00\x01", EOP),
        ("read with data", rb + b"\x00", EOP),
        ("read with EEP", rb, EEP),
        ("EOP right after write header", gb[:hl], EOP),
        # EEP right after the header CRC: silently dropped.
        ("EEP right after write header", gb[:hl], EEP),
        ("EEP right after zero-length write header",
         cmd(WR | R | I, addr=0x3000, length=0).build()[:hl], EEP),
        ("EEP right after bad-key header",
         cmd(WR | R | I, key=0x21, addr=0x3000, length=2, data=b"\x01\x02").build()[:hl], EEP),
        ("EEP right after RMW header", rmw()[:hl], EEP),
        # RMW: data errors take precedence over the authorisation checks.
        ("rmw bad key, bad data CRC", bad_dcrc(rmw(key=0x21)), EOP),
        ("rmw bad TLA, bad data CRC", bad_dcrc(rmw(tla=0x55)), EOP),
        ("rmw bad key, EEP in data", rmw(key=0x21)[:hl + 2], EEP),
        ("rmw bad key, too much data", rmw(key=0x21) + b"\x00", EOP),
        ("rmw bad key", rmw(key=0x21), EOP),
        ("rmw bad TLA", rmw(tla=0x55), EOP),
        ("rmw out of range, bad data CRC", bad_dcrc(cmd(rm.CMD_RMW_INC, ext=0x01, addr=0,
                                                        length=4, data=rmw_data).build()), EOP),
        ("rmw out of range", cmd(rm.CMD_RMW_INC, ext=0x01, addr=0, length=4,
                                 data=rmw_data).build(), EOP),
        ("verified bad CRC", (lambda b: b[:-1] + bytes([b[-1] ^ 0x80]))(
            cmd(WR | V | R | I, addr=0x3010, length=4, data=b"\x01\x02\x03\x04").build()), EOP),
        ("verified early EOP", cmd(WR | V | R | I, addr=0x3010, length=4,
                                   data=b"\x01\x02\x03\x04").build()[:hl + 1], EOP),
        ("verified too much data", cmd(WR | V | R | I, addr=0x3010, length=4,
                                       data=b"\x01\x02\x03\x04").build() + b"\x00", EOP),
        ("verified EEP in data", cmd(WR | V | R | I, addr=0x3010, length=4,
                                     data=b"\x01\x02\x03\x04").build()[:hl + 2], EEP),
        ("verified EEP after data CRC", cmd(WR | V | R | I, addr=0x3010, length=4,
                                            data=b"\x01\x02\x03\x04").build(), EEP),
        # The instruction is checked before the TLA (5.x.3.4 before 5.x.3.5).
        ("reserved packet type 10, bad TLA", cmd(rm.CMD_READ_INC, tla=0x55, addr=0x3000, length=4,
                                                 packet_type=0b10).build(), EOP),
        ("reserved packet type 11, bad TLA, no reply",
         cmd(WR | I, tla=0x55, addr=0x3000, length=1, data=b"\x01", packet_type=0b11).build(), EOP),
        ("invalid code 0110, bad TLA", cmd(0b0110, tla=0x55, addr=0x3000, length=4).build(), EOP),
        # Silently dropped packets.
        ("header CRC error", gb[:hl - 1] + bytes([gb[hl - 1] ^ 0xFF]) + gb[hl:], EOP),
        ("truncated header", gb[:10], EOP),
        ("truncated header EEP", gb[:5], EEP),
        ("empty packet", b"", EOP),
        ("empty packet EEP", b"", EEP),
        ("one byte", b"\xFE", EOP),
        ("non-RMAP protocol", bytes([TLA, 0x02, 0x4C, 0x00, 0x11, 0x22]), EOP),
        # ECSS-E-ST-50-51C: extended protocol identifier (not supported,
        # 5.2.3b), reserved 0xFF (5.2.2c) and a project-assigned identifier
        # (5.2.4a) are all discarded.
        ("extended protocol id", bytes([TLA, 0x00, 0x01, 0x00, 0x4C, 0x00, 0x11]), EOP),
        ("protocol id 0xFF", bytes([TLA, 0xFF, 0x4C, 0x00, 0x11, 0x22]), EOP),
        ("protocol id 0xF0", bytes([TLA, 0xF0, 0x4C, 0x00, 0x11, 0x22]), EOP),
        ("extended protocol id, two bytes", bytes([TLA, 0x00]), EOP),
        ("reply packet", rm.build_reply(rd, 0, b"\x01\x02\x03\x04"), EOP),
    ]
    for name, body, end in cases:
        await env.transact(body, end, what=name)
    # The target still works afterwards.
    await env.transact(gb, what="good write after errors")
    await env.transact(rb, what="good read after errors")


@cocotb.test()
async def memory_errors(dut):
    """AXI SLVERR handling: write, verified write, RMW, and reads."""
    env = Env(dut)
    await env.start()
    env.preload(0x4000, bytes(range(32)))
    env.set_error_words({0x4008})
    cases = [
        ("stream write hits error", cmd(WR | R | I, addr=0x4002, length=12, data=bytes(range(12)))),
        ("stream write no reply", cmd(WR | I, addr=0x4006, length=4, data=bytes(4))),
        ("verified write hits error", cmd(WR | V | R | I, addr=0x4004, length=8, data=bytes(8))),
        ("rmw hits error", cmd(rm.CMD_RMW_INC, addr=0x4007, length=4, data=b"\x01\x02\xFF\xFF")),
        ("read first word error", cmd(rm.CMD_READ_INC, addr=0x4009, length=6)),
        ("read later word error", cmd(rm.CMD_READ_INC, addr=0x4001, length=12)),
        ("read clean", cmd(rm.CMD_READ_INC, addr=0x4010, length=8)),
    ]
    for i, (name, c) in enumerate(cases):
        c.tid = 0x200 + i
        await env.transact(c.build(), what=name)


@cocotb.test()
async def memory_error_variants(dut):
    """DECERR is an error like SLVERR; a streamed write that also has a
    packet error reports the packet error (the memory error does not
    override it); a read error ends the reply with EEP, also when the output
    is stalled."""
    env = Env(dut, seed=5)
    await env.start()
    env.preload(0x4000, bytes(range(32)))
    env.set_error_words({0x4008})
    env.axil.err_resp = 3
    for i, (name, c) in enumerate([
        ("DECERR write", cmd(WR | R | I, addr=0x4004, length=8, data=bytes(8))),
        ("DECERR read", cmd(rm.CMD_READ_INC, addr=0x4008, length=4)),
    ]):
        c.tid = 0x280 + i
        await env.transact(c.build(), what=name)
    env.axil.err_resp = 2
    w = cmd(WR | R | I, addr=0x4002, length=12, data=bytes(range(12)), tid=0x290).build()
    hl = 16
    for name, body, end in [
        ("stream write error and data CRC error", w[:-1] + bytes([w[-1] ^ 0x01]), EOP),
        ("stream write error and early EOP", w[:hl + 10], EOP),
        ("stream write error and EEP", w[:hl + 11], EEP),
        ("stream write error and too much data", w + b"\x00", EOP),
    ]:
        exp = await env.transact(body, end, what=name)
        assert exp.status not in (rm.ST_OK, rm.ST_GENERAL), name
    # The output stalled while the last good byte is held: the read error
    # arrives with the beat still pending, and the EEP waits for it.
    for k in range(4):
        c = cmd(rm.CMD_READ_INC, addr=0x4007, length=4, tid=0x2A0 + k)
        task = cocotb.start_soon(env.transact(c.build(), what=f"read error, EEP held, {k}"))
        await wait_state(env.clk, dut.state, S_TX_DATA, "state S_TX_DATA")
        await ClockCycles(env.clk, k)
        env.sink.ready_prob = 0.0
        await ClockCycles(env.clk, 30)
        env.sink.ready_prob = 1.0
        await task


@cocotb.test()
async def stat_done_after_reply_eop(dut):
    """stat_done waits until the reply EOP has been accepted."""
    env = Env(dut)
    await env.start()
    c = cmd(rm.CMD_READ_INC, addr=0x100, length=4, tid=0x31)
    exp = env.model.execute(c.build())
    env.src.send(c.build())
    await wait_state(env.clk, dut.state, S_TX_EOP, "state S_TX_EOP")
    env.sink.ready_prob = 0.0
    await ClockCycles(env.clk, 50)
    assert env.events.empty(), "stat_done before the reply EOP was taken"
    env.sink.ready_prob = 1.0
    assert await env.next_event() == ("done", 0)
    assert (await env.sink.recv()) == (exp.reply, EOP)


@cocotb.test()
async def authorisation_hook(dut):
    """Commands rejected by the authorisation hook return status 10."""
    def auth(instr, ext, addr, length):
        return 0x5000 <= addr and addr + length <= 0x5100
    env = Env(dut, auth=auth)
    await env.start()
    await env.transact(cmd(WR | R | I, addr=0x5000, length=4, data=b"\x01\x02\x03\x04",
                           tid=1).build(), what="authorised")
    await env.transact(cmd(WR | R | I, addr=0x50FE, length=4, data=b"\x01\x02\x03\x04",
                           tid=2).build(), what="crosses window")
    await env.transact(cmd(rm.CMD_READ_INC, addr=0x4000, length=4, tid=3).build(),
                       what="outside window")
    await env.transact(cmd(WR | I, addr=0x6000, length=1, data=b"\x01",
                           tid=4).build(), what="rejected no reply")
    rmw_bad = cmd(rm.CMD_RMW_INC, addr=0x6000, length=4, data=b"\x01\x02\xFF\xFF",
                  tid=5).build()
    await env.transact(rmw_bad, what="rmw rejected")
    await env.transact(rmw_bad[:-1] + bytes([rmw_bad[-1] ^ 0x01]),
                       what="rmw rejected, bad data CRC wins")
    await env.transact(cmd(rm.CMD_RMW_INC, addr=0x5004, length=4, data=b"\x01\x02\xFF\xFF",
                           tid=6).build(), what="rmw authorised")
    # The hook gets every header field (5.3.3.4.8, 5.4.3.4.9, 5.5.3.4.15).
    c = cmd(rm.CMD_READ_INC, addr=0x5010, length=4, tid=0xA55A, ila=0x3C, ext=0x00)
    env.auth_log.clear()
    await env.transact(c.build(), what="hook fields")
    got = env.auth_log[0]
    assert (got["tla"], got["instr"], got["key"], got["ila"], got["tid"], got["ext"],
            got["addr"], got["len"]) == (TLA, c.instr, KEY, 0x3C, 0xA55A, 0, 0x5010, 4), got


@cocotb.test()
async def rmw_checks_before_authorisation(dut):
    """RMW: no authorisation request and no memory access unless the data,
    mask, data CRC and EOP are good; the request follows the EOP
    (5.5.3.4.8, 5.5.3.4.15)."""
    env = Env(dut)
    await env.start()
    env.preload(0x5000, bytes(range(16)))
    good = cmd(rm.CMD_RMW_INC, addr=0x5002, length=4, data=b"\xAB\xCD\xF0\xFF", tid=0x41,
               ila=0x21)
    gb = good.build()
    hl = len(good.header())
    bad = [
        ("bad data CRC", gb[:-1] + bytes([gb[-1] ^ 0x04]), EOP),
        ("truncated by EOP in data", gb[:hl + 2], EOP),
        ("truncated by EOP before data CRC", gb[:-1], EOP),
        ("EEP in data", gb[:hl + 3], EEP),
        ("EEP after data CRC", gb, EEP),
        ("too much data", gb + b"\x00", EOP),
    ]
    for name, body, end in bad:
        reads, writes = env.axil.reads, env.axil.writes
        await env.transact(body, end, what=f"rmw {name}")
        assert env.auth_log == [], f"rmw {name}: authorisation requested"
        assert (env.axil.reads, env.axil.writes) == (reads, writes), f"rmw {name}: AXI access"
    m0 = env.markers
    await env.transact(gb, what="rmw good")
    assert len(env.auth_log) == 1 and env.auth_log[0]["markers"] == m0 + 1, env.auth_log
    assert (env.auth_log[0]["ila"], env.auth_log[0]["tid"]) == (0x21, 0x41)


@cocotb.test()
async def rmw_write_error_after_read(dut):
    """RMW whose write fails after a good read: status 1, no data returned;
    words before the failing one stay modified."""
    env = Env(dut)
    await env.start()
    env.preload(0x4100, bytes(range(0x20, 0x30)))
    env.set_error_words((), write_only={0x4108})
    cases = [
        ("rmw write error", cmd(rm.CMD_RMW_INC, addr=0x4108, length=8,
                                data=b"\x01\x02\x03\x04\xFF\xFF\xFF\xFF")),
        ("rmw spanning, second word write error",
         cmd(rm.CMD_RMW_INC, addr=0x4106, length=8, data=b"\x11\x22\x33\x44\xFF\xFF\xFF\xFF")),
        ("verified write, write error", cmd(WR | V | R | I, addr=0x4104, length=8, data=bytes(8))),
        ("rmw clean", cmd(rm.CMD_RMW_INC, addr=0x4100, length=4, data=b"\x55\x66\xFF\x0F")),
    ]
    for i, (name, c) in enumerate(cases):
        c.tid = 0x300 + i
        reads = env.axil.reads
        exp = await env.transact(c.build(), what=name)
        if c.code == rm.CMD_RMW_INC:
            assert env.axil.reads > reads, f"{name}: no read"
        if i < 3:
            assert exp.status == rm.ST_GENERAL and rm.parse_reply(exp.reply).data == b"", name


@cocotb.test(skip=PARAMS.get("ADDR_WIDTH", 32) != 40)
async def extended_address_40bit(dut):
    """ADDR_WIDTH = 40: the extended address selects memory; incrementing
    accesses carry across 0x00_FFFF_FFFF; the top of the space is the
    limit."""
    env = Env(dut)
    await env.start()
    cases = [
        ("write across ext 0 -> 1", cmd(WR | R | I, ext=0x00, addr=0xFFFFFFFE, length=4,
                                        data=b"\xA1\xA2\xA3\xA4")),
        ("read ext 1", cmd(rm.CMD_READ_INC, ext=0x01, addr=0x00000000, length=2)),
        ("read across ext 0 -> 1", cmd(rm.CMD_READ_INC, ext=0x00, addr=0xFFFFFFFD, length=5)),
        ("rmw across ext 0 -> 1", cmd(rm.CMD_RMW_INC, ext=0x00, addr=0xFFFFFFFF, length=4,
                                      data=b"\x0F\xF0\xFF\xFF")),
        ("write top of space", cmd(WR | R | I, ext=0xFF, addr=0xFFFFFFF0, length=16,
                                   data=bytes(16))),
        ("write past top of space", cmd(WR | R | I, ext=0xFF, addr=0xFFFFFFF0, length=17,
                                        data=bytes(17))),
        ("noinc at top of space", cmd(rm.CMD_READ_SINGLE, ext=0xFF, addr=0xFFFFFFFC, length=8)),
    ]
    for i, (name, c) in enumerate(cases):
        c.tid = 0x400 + i
        await env.transact(c.build(), what=name)
    assert env.mem_dut.read((1 << 32) + 1) == 0xA4


@cocotb.test(skip=PARAMS.get("VERIFY_BYTES", 8) != 8)
async def large_data_length(dut):
    """Data lengths past 16 bits: a 65,541-byte incrementing write and its
    read back."""
    env = Env(dut)
    await env.start()
    n = (1 << 16) + 5
    rng = random.Random(16)
    data = bytes(rng.randrange(256) for _ in range(n))
    await env.transact(cmd(WR | R | I, addr=0x10003, length=n, data=data, tid=0x501).build(),
                       what="large write", timeout=1000000)
    exp = await env.transact(cmd(rm.CMD_READ_INC, addr=0x10003, length=n, tid=0x502).build(),
                             what="large read", timeout=1000000)
    assert rm.parse_reply(exp.reply).data == data


def random_command(rng, tid):
    """Random command: mostly valid, with a share of invalid fields."""
    code = rng.choice([rm.CMD_READ_SINGLE, rm.CMD_READ_INC, rm.CMD_RMW_INC]
                      + list(range(8, 16)) + [rng.randrange(16)])
    if code == rm.CMD_RMW_INC:
        length = rng.choice([0, 2, 4, 6, 8, 8, 8, 3])
    elif code & 0b1100 == 0b1100:
        length = rng.choice([0, 1, 4, 7, 8, 8, 9])
    else:
        length = rng.choice([0, 1, 2, 3, 4, 5, 8, 13, 31, 64, 150, 333])
    data = bytes(rng.randrange(256) for _ in range(length))
    ra_len = rng.choice([0, 0, 0, 4, 8, 12])
    ra = bytes(rng.choice([0, 0, rng.randrange(256)]) for _ in range(ra_len))
    c = cmd(code, addr=0x8000 + rng.randrange(256), length=length, data=data,
            tid=tid, reply_addr=ra, ila=rng.randrange(256))
    if rng.random() < 0.05:
        c.key ^= 1
    if rng.random() < 0.03:
        c.tla ^= 0x10
    body = c.build()
    end = EOP
    r = rng.random()
    if r < 0.04 and len(body) > 1:
        body = body[:rng.randrange(1, len(body))]       # truncated
    elif r < 0.07:
        end = EEP
    elif r < 0.10:
        i = rng.randrange(len(body))
        body = body[:i] + bytes([body[i] ^ (1 << rng.randrange(8))]) + body[i + 1:]
    elif r < 0.12:
        body += bytes([rng.randrange(256)])
    return body, end


@cocotb.test()
async def random_with_backpressure(dut):
    """Randomised commands with stream and AXI back-pressure."""
    env = Env(dut, idle_prob=0.3, ready_prob=0.6, mem_delay=0.4, seed=77)
    await env.start()
    env.set_error_words({0x8040})
    rng = random.Random(1234)
    for n in range(400):
        body, end = random_command(rng, n)
        await env.transact(body, end, what=f"random #{n}")


@cocotb.test()
async def long_accesses(dut):
    """Incrementing reads and writes of many words, from every byte lane and
    across a 4 KiB boundary, with the stream or the memory being the slow
    side. With MEM_BURST > 1 the bursts are the aligned ones, and nothing is
    read past the commanded length."""
    burst = int(dut.MEM_BURST.value)
    rng = random.Random(41)
    env = Env(dut, seed=9)
    await env.start()
    tid = 0x600
    for idle, ready, delay, latency in [(0.0, 1.0, 0.0, 0), (0.0, 1.0, 0.0, 200),
                                        (0.8, 0.3, 0.0, 0), (0.2, 0.8, 0.6, 5)]:
        env.src.idle_prob, env.sink.ready_prob = idle, ready
        env.axil.delay_prob, env.axil.latency = delay, latency
        for k in range(8):
            addr = 0x2000 - rng.randrange(1, 90) + k % 4
            n = rng.choice([4 * burst, 4 * burst + 1, 97, 200, 311])
            data = bytes(rng.randrange(256) for _ in range(n))
            env.preload(addr & ~3, bytes(n + 8))
            for code, body in ((WR | R | I, data), (WR | I, data[::-1]), (rm.CMD_READ_INC, b"")):
                tid += 1
                env.axil.bursts = []
                await env.transact(cmd(code, addr=addr, length=n, data=body, tid=tid).build(),
                                   what=f"{n} bytes at {addr:#x}, code {code:#x}, latency {latency}")
                if burst > 1:
                    d = "w" if code & 8 else "r"
                    assert env.axil.bursts == [(d, *b) for b in aligned_bursts(addr, n, burst)]


@cocotb.test()
async def single_word_accesses(dut):
    """Single-address, verified and read-modify-write commands never use a
    burst nor read ahead: one access per word."""
    env = Env(dut, seed=10)
    await env.start()
    env.preload(0x7000, bytes(range(64)))
    for i, (c, words) in enumerate([
        (cmd(WR | R, addr=0x7000, length=40, data=bytes(range(40))), 10),
        (cmd(rm.CMD_READ_SINGLE, addr=0x7000, length=40), 10),
        (cmd(WR | V | R | I, addr=0x7001, length=8, data=bytes(8)), 3),
        (cmd(rm.CMD_RMW_INC, addr=0x7008, length=8, data=b"\x11\x22\x33\x44\xFF\x0F\xF0\xFF"), 2),
    ]):
        c.tid = 0x680 + i
        before = env.axil.reads + env.axil.writes
        env.axil.bursts = []
        await env.transact(c.build(), what=f"single-word access {i}")
        assert env.axil.reads + env.axil.writes - before == words, i
        assert all(n == 1 for _, _, n in env.axil.bursts), env.axil.bursts


@cocotb.test()
async def long_access_errors(dut):
    """A memory error at every word of a long access: a write stops there
    (with bursts, after that burst), a read ends with EEP at that word. A
    packet error at the same time takes precedence, and the next command
    sees nothing of the failed one."""
    env = Env(dut, seed=11)
    await env.start()
    n, base = 163, 0x5000 - 22
    rng = random.Random(6)
    env.preload(0x4F00, bytes(rng.randrange(256) for _ in range(512)))
    tid = 0x700
    for k, word in enumerate(range(base & ~3, base + n, 4)):
        env.axil.latency = (0, 3, 30)[k % 3]
        env.sink.ready_prob = (1.0, 0.2)[k % 2]
        data = bytes(rng.randrange(256) for _ in range(n))
        w = cmd(WR | R | I, addr=base, length=n, data=data, tid=tid).build()
        env.set_error_words({word})
        exp = await env.transact(w, what=f"write, error at {word:#x}")
        assert exp.status == rm.ST_GENERAL
        cut, end, st = [(w[:-1], EOP, rm.ST_EARLY_EOP), (w[:-1 - k], EEP, rm.ST_EEP),
                        (w[:-1] + bytes([w[-1] ^ 1]), EOP, rm.ST_BAD_DCRC),
                        (w + b"\x00", EOP, rm.ST_TOO_MUCH)][k % 4]
        exp = await env.transact(cut, end, what=f"bad packet, error at {word:#x}")
        assert exp.status == st
        exp = await env.transact(cmd(rm.CMD_READ_INC, addr=base, length=n, tid=tid + 1).build(),
                                 what=f"read, error at {word:#x}")
        assert exp.reply_eep or word == base & ~3
        env.set_error_words(set())
        await env.transact(cmd(rm.CMD_READ_INC, addr=base + 1, length=9, tid=tid + 2).build(),
                           what="read after an error")
        await env.transact(cmd(WR | R | I, addr=base + 2, length=9, data=bytes(9),
                               tid=tid + 3).build(), what="write after an error")
        tid += 4


@cocotb.test()
async def truncated_long_writes(dut):
    """A write cut short at any byte leaves its whole words in memory, and
    not the partial one."""
    env = Env(dut, seed=12)
    await env.start()
    n = 75
    data = bytes((i * 7 + 1) & 0xFF for i in range(n))
    w = cmd(WR | R | I, addr=0x6FE1, length=n, data=data, tid=0x800).build()
    for cut in range(1, n + 1):
        env.preload(0x6FE0, bytes(80))
        await env.transact(w[:16 + cut], EEP if cut % 2 else EOP, what=f"cut after {cut} bytes")


@cocotb.test(skip=PARAMS.get("MEM_BURST", 1) < 16)
async def burst_throughput(dut):
    """With bursts of 16 words or more the target keeps up with one character
    per clock on a memory that takes 20 clocks to answer. A last write burst
    starts once its words have all arrived, so it adds its own length."""
    env = Env(dut, seed=13)
    await env.start()
    env.axil.latency = 20
    n = 2048
    data = bytes((i * 11) & 0xFF for i in range(n))
    for code, body in ((WR | R | I, data), (rm.CMD_READ_INC, b"")):
        task = cocotb.start_soon(env.transact(
            cmd(code, addr=0x9003, length=n, data=body, tid=0x900).build(), what="throughput"))
        clocks = 0
        while not task.done():
            await RisingEdge(env.clk)
            clocks += 1
        dut._log.info("code %#x: %d bytes in %d clocks", code, n, clocks)
        assert clocks < n + 134 + env.axil.burst, (code, clocks)
