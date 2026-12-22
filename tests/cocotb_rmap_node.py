# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb regression for rtl/rmap_node.v (demux + target + initiator + arb).

The node's transmit stream is looped back to its receive stream by a
store-and-forward Python bridge, so the initiator talks to the node's own
target. The bridge also injects external RMAP commands and non-RMAP packets
and captures the target's replies to the external commands.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.queue import Queue
from cocotb.triggers import ClockCycles, RisingEdge

import rmap_model as rm
from rmap_model import EOP, Command, Memory, TargetConfig, TargetModel
from sim_models import (AxilMemory, InitiatorDriver, NCharSink, NCharSource,
                        heartbeat)

TLA = 0xFE
KEY = 0x33
EXT_ILA = 0x99          # initiator logical address of the external initiator


class Env:
    def __init__(self, dut, seed=1, stall=0.0):
        self.dut = dut
        self.clk = dut.clk
        self.mem = Memory()
        self.tx = NCharSink(dut, "m_axis", self.clk, 1.0 - stall, seed)
        self.rx = NCharSource(dut, "s_axis", self.clk, stall, seed + 1)
        self.oth_out = NCharSink(dut, "m_oth", self.clk, 1.0 - stall, seed + 2)
        self.oth_in = NCharSource(dut, "s_oth", self.clk, stall, seed + 3)
        self.axil = AxilMemory(dut, "m_axi", self.clk, self.mem, stall, seed + 4)
        self.ini = InitiatorDriver(dut, self.clk, "", stall, 1.0 - stall, seed + 5)
        self.ext_replies: Queue = Queue()
        self.unexpected = 0

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(dut, 500.0, "rmap_node"))
        dut.cfg_tla.value = TLA
        dut.cfg_key.value = KEY
        dut.cfg_timeout.value = 50000
        dut.hold.value = 0
        dut.tgt_enable.value = 1
        dut.rst.value = 1
        await ClockCycles(self.clk, 5)
        dut.rst.value = 0
        cocotb.start_soon(self._bridge())
        cocotb.start_soon(self._auth())
        cocotb.start_soon(self._stats())
        await ClockCycles(self.clk, 2)

    async def _auth(self):
        # Accept everything, combinationally-style (ack follows req).
        while True:
            await RisingEdge(self.clk)
            self.dut.auth_ok.value = 1
            self.dut.auth_ack.value = self.dut.auth_req.value

    async def _stats(self):
        while True:
            await RisingEdge(self.clk)
            if self.dut.ini_stat_unexpected.value == 1:
                self.unexpected += 1

    async def _bridge(self):
        """Loop transmitted packets back, except replies to EXT_ILA."""
        while True:
            body, end = await self.tx.recv(timeout_cycles=10**9)
            is_ext_reply = (len(body) >= 3 and body[0] == EXT_ILA and
                            body[1] == rm.PROTOCOL_ID and body[2] >> 6 == 0)
            if is_ext_reply:
                self.ext_replies.put_nowait((body, end))
            else:
                self.rx.send(body, end)

    async def ext_reply(self, timeout=50000):
        for _ in range(timeout):
            if not self.ext_replies.empty():
                return self.ext_replies.get_nowait()
            await RisingEdge(self.clk)
        raise AssertionError("timeout waiting for external reply")


def cmd(code, **kw):
    kw.setdefault("tla", TLA)
    kw.setdefault("key", KEY)
    return Command(code=code, **kw)


WR, V, R, I = rm.CMD_WRITE, rm.FLAG_VERIFY, rm.FLAG_REPLY, rm.FLAG_INC


@cocotb.test()
async def self_loop_rmap(dut):
    """Initiator -> own target over the loop: writes, reads, RMW."""
    env = Env(dut, seed=3)
    await env.start()
    shadow = Memory()
    model = TargetModel(TargetConfig(tla=TLA, key=KEY), shadow)
    rng = random.Random(7)
    for n in range(150):
        code = rng.choice([rm.CMD_READ_INC, rm.CMD_RMW_INC, WR | R | I, WR | I,
                           WR | V | R | I, rm.CMD_READ_SINGLE])
        length = rng.choice([0, 2, 4, 8]) if code == rm.CMD_RMW_INC else \
            rng.choice([1, 4, 8]) if code & V else rng.choice([0, 1, 3, 7, 16, 40])
        c = cmd(code, addr=0x100 + rng.randrange(128), length=length,
                data=bytes(rng.randrange(256) for _ in range(length)), tid=n,
                ila=0x40)
        exp = model.execute(c.build())
        st, err, tid, data = await env.ini.transact(c)
        assert (st, err, tid) == (exp.status, 0, n), (n, st, err, tid)
        if exp.reply is not None and not (code & WR):
            assert data == rm.parse_reply(exp.reply).data, f"#{n}"
    # Let the last no-reply write drain through the loop.
    await ClockCycles(env.clk, 200)
    assert env.mem.data == shadow.data
    assert env.unexpected == 0


@cocotb.test()
async def mixed_traffic(dut):
    """Own transactions interleaved with external commands and other
    protocol packets in both directions, under back-pressure."""
    env = Env(dut, seed=9, stall=0.3)
    await env.start()
    rng = random.Random(21)
    shadow = Memory()
    model = TargetModel(TargetConfig(tla=TLA, key=KEY), shadow)

    async def external():
        for n in range(40):
            data = bytes(rng.randrange(256) for _ in range(6))
            c = cmd(WR | R | I, addr=0x800 + 8 * n, length=6, data=data,
                    tid=0x5000 + n, ila=EXT_ILA)
            exp = model.execute(c.build())
            env.rx.send(c.build(), EOP)
            body, end = await env.ext_reply()
            assert (body, end) == (exp.reply, EOP), f"external #{n}"

    async def other():
        for n in range(30):
            # Any protocol id but RMAP's goes to m_oth: legacy (0xEE),
            # extended (0x00), reserved (0xFF), CCSDS (0x02), project (0xF5).
            pid = (0xEE, 0x00, 0xFF, 0x02, 0xF5)[n % 5]
            pkt = bytes([0x12, pid, n]) + bytes(rng.randrange(256) for _ in range(n % 9))
            env.rx.send(pkt, EOP)
            body, end = await env.oth_out.recv(timeout_cycles=50000)
            assert (body, end) == (pkt, EOP), f"other in #{n}"
            # Other traffic sent by the user also loops back to m_oth.
            short = bytes([0x01, n])[: 1 + n % 2]
            mark = rm.EEP if n % 3 == 0 else EOP
            env.oth_in.send(short, mark)
            body, end = await env.oth_out.recv(timeout_cycles=50000)
            assert (body, end) == (short, mark), f"other out #{n}"

    t_ext = cocotb.start_soon(external())
    t_oth = cocotb.start_soon(other())
    for n in range(60):
        data = bytes(rng.randrange(256) for _ in range(12))
        c = cmd(WR | R | I, addr=0x400 + 16 * n, length=12, data=data, tid=n, ila=0x40)
        model.execute(c.build())
        st, err, tid, _ = await env.ini.transact(c)
        assert (st, err, tid) == (0, 0, n)
        rd = cmd(rm.CMD_READ_INC, addr=0x400 + 16 * n, length=12, tid=0x1000 + n, ila=0x40)
        model.execute(rd.build())
        st, err, tid, got = await env.ini.transact(rd)
        assert (st, err, tid, got) == (0, 0, 0x1000 + n, data)
    await t_ext
    await t_oth
    await ClockCycles(env.clk, 100)
    assert env.mem.data == shadow.data
    assert env.unexpected == 0
