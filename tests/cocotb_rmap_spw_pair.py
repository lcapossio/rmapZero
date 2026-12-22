# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Integration regression: RMAP over a real SpaceWire link.

tb/rmap_spw_pair_tb.v pairs an rmap_node_axil with a spacewire_reloaded
spw_axi_top on each side (A at 20 MHz, B at 30 MHz) with the D/S lines
cross-connected. Both links are brought up through the spw_axi_top CSRs,
the RMAP nodes are configured through their own registers, then each
side's initiator accesses the other side's target memory (commands, PIO
data and responses all through the registers).
"""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer

import rmap_model as rm
from rmap_model import Command, Memory, TargetConfig, TargetModel
from sim_models import AxilCsrMaster, AxilMaster, AxilMemory, Rmap, RmapCsrDriver, heartbeat

# spw_axi_top CSR map (spacewire_reloaded README).
SPW_CORE_ID = 0x00
SPW_CONTROL = 0x08
SPW_STATUS = 0x0C
SPW_TXDIVCNT = 0x10
CTRL_AUTOSTART = 1 << 1
CTRL_LINKSTART = 1 << 2
STATUS_RUNNING = 1 << 2

TLA = {"a": 0x10, "b": 0x20}
KEY = {"a": 0x0A, "b": 0x0B}
# Run-state TX divider: 10 Mbit/s on both sides (20 MHz / 2, 30 MHz / 3).
TXDIV = {"a": 1, "b": 2}
PERIOD_PS = {"a": 50000, "b": 33334}   # 20 MHz and ~30 MHz

WR, V, R, I = rm.CMD_WRITE, rm.FLAG_VERIFY, rm.FLAG_REPLY, rm.FLAG_INC


class Side:
    def __init__(self, dut, x, seed):
        self.x = x
        self.dut = dut
        self.clk = getattr(dut, f"{x}_clk")
        self.mem = Memory()
        self.shadow = Memory()
        self.model = TargetModel(TargetConfig(tla=TLA[x], key=KEY[x]), self.shadow)
        self.csr = AxilMaster(dut, f"{x}_csr", self.clk)
        self.axil = AxilMemory(dut, f"{x}_mem", self.clk, self.mem, 0.2, seed)
        self.rmap = RmapCsrDriver(AxilCsrMaster(dut, f"{x}_rcsr", self.clk,
                                                random.Random(seed + 1), max_delay=1))

    def s(self, name):
        return getattr(self.dut, f"{self.x}_{name}")

    async def start(self):
        cocotb.start_soon(Clock(self.clk, PERIOD_PS[self.x], unit="ps").start())
        self.s("rst").value = 1
        await ClockCycles(self.clk, 10)
        self.s("rst").value = 0
        await self.rmap.init()
        await self.rmap.setup(tla=TLA[self.x], key=KEY[self.x], timeout=200000)

    async def unexpected(self):
        return await self.rmap.rd(Rmap.INI_UNEXPECTED_COUNT)

    async def link_up(self):
        assert await self.csr.read(SPW_CORE_ID) == 0x53505752    # "SPWR"
        await self.csr.write(SPW_TXDIVCNT, TXDIV[self.x])
        await self.csr.write(SPW_CONTROL, CTRL_AUTOSTART | CTRL_LINKSTART)


async def bring_up(dut):
    cocotb.start_soon(heartbeat(dut, 200.0, "rmap_spw_pair"))
    a = Side(dut, "a", 100)
    b = Side(dut, "b", 200)
    await a.start()
    await b.start()
    await a.link_up()
    await b.link_up()
    for _ in range(200):
        await Timer(5, unit="us")
        sa = await a.csr.read(SPW_STATUS)
        sb = await b.csr.read(SPW_STATUS)
        if sa & STATUS_RUNNING and sb & STATUS_RUNNING:
            dut._log.info("SpaceWire link running on both sides")
            return a, b
    raise AssertionError("SpaceWire link did not reach Run")


def remote_cmd(src, dst, code, **kw):
    """Command from side src's initiator to side dst's target."""
    return Command(code=code, tla=TLA[dst.x], key=KEY[dst.x], ila=TLA[src.x], **kw)


async def check(src, dst, c):
    """Run c from src to dst and compare with dst's model."""
    exp = dst.model.execute(c.build())
    st, err, tid, data = await src.rmap.transact(c)
    assert err == 0, f"{src.x}->{dst.x} tid {c.tid}: rsp_err {err}"
    assert (st, tid) == (exp.status, c.tid), (src.x, c.tid, st, exp.status)
    if exp.reply is not None and not (c.code & WR):
        assert data == rm.parse_reply(exp.reply).data, f"{src.x}->{dst.x} tid {c.tid}"
    return st


@cocotb.test()
async def link_rmap_directed(dut):
    """Writes, reads, RMW and error replies in both directions."""
    a, b = await bring_up(dut)
    for src, dst in ((a, b), (b, a)):
        data = bytes(range(0x30, 0x30 + 23))
        await check(src, dst, remote_cmd(src, dst, WR | R | I, addr=0x1001, length=23,
                                         data=data, tid=1))
        await check(src, dst, remote_cmd(src, dst, rm.CMD_READ_INC, addr=0x1001,
                                         length=23, tid=2))
        await check(src, dst, remote_cmd(src, dst, WR | V | R | I, addr=0x1100, length=8,
                                         data=bytes(range(8)), tid=3))
        await check(src, dst, remote_cmd(src, dst, rm.CMD_RMW_INC, addr=0x1102, length=4,
                                         data=b"\xAA\x55\xF0\x0F", tid=4))
        await check(src, dst, remote_cmd(src, dst, rm.CMD_READ_INC, addr=0x1100,
                                         length=8, tid=5))
        bad_key = remote_cmd(src, dst, rm.CMD_READ_INC, addr=0x1000, length=4, tid=6)
        bad_key.key ^= 0xFF
        assert await check(src, dst, bad_key) == rm.ST_BAD_KEY
        await check(src, dst, remote_cmd(src, dst, WR | I, addr=0x1200, length=5,
                                         data=b"hello", tid=7))
        await check(src, dst, remote_cmd(src, dst, rm.CMD_READ_INC, addr=0x1200,
                                         length=5, tid=8))
    assert a.mem.data == a.shadow.data
    assert b.mem.data == b.shadow.data
    assert await a.unexpected() == 0 and await b.unexpected() == 0


@cocotb.test()
async def link_rmap_concurrent(dut):
    """Both initiators run random transactions at the same time, so each
    link direction carries interleaved commands and replies."""
    a, b = await bring_up(dut)

    async def traffic(src, dst, seed, count):
        rng = random.Random(seed)
        for n in range(count):
            code = rng.choice([rm.CMD_READ_INC, rm.CMD_RMW_INC, WR | R | I,
                               WR | V | R | I, rm.CMD_READ_SINGLE, WR | R])
            length = rng.choice([0, 2, 4, 8]) if code == rm.CMD_RMW_INC else \
                rng.choice([1, 4, 8]) if code & V else rng.choice([0, 1, 5, 16, 32])
            c = remote_cmd(src, dst, code, addr=0x2000 + rng.randrange(64), length=length,
                           data=bytes(rng.randrange(256) for _ in range(length)),
                           tid=0x100 + n)
            await check(src, dst, c)

    ta = cocotb.start_soon(traffic(a, b, 1, 25))
    tb = cocotb.start_soon(traffic(b, a, 2, 25))
    await ta
    await tb
    assert a.mem.data == a.shadow.data
    assert b.mem.data == b.shadow.data
    assert await a.unexpected() == 0 and await b.unexpected() == 0
