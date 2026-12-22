# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb regression for rtl/rmap_node_axil.v with PIO FIFOs (PIO_ENABLE=1).

Everything is driven through the AXI4-Lite registers. The far end of the
link is the Python TargetModel (answering the node's initiator) or packets
built by the test (exercising the node's target). The tests read the FIFO
depth from CAP1, so they also run with a small PIO_DEPTH_LOG2.
"""

from __future__ import annotations

import itertools
import json
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge
from cocotbext.axi import AxiLiteBus, AxiLiteMaster

import rmap_model as rm
from rmap_model import EEP, EOP, Command, Memory, TargetConfig, TargetModel
from sim_models import (AxilCsrMaster, AxilMemory, NCharSink, NCharSource, Rmap,
                        RmapCsrDriver, heartbeat)

PARAMS = json.loads(os.environ.get("RMAP_PARAMS", "{}"))
MAX_PATH = PARAMS.get("MAX_PATH", 8)
DEPTH = 1 << PARAMS.get("PIO_DEPTH_LOG2", 6)
FAR_TLA, FAR_KEY = 0x31, 0x5C            # Python target at the far end
WR, V, R, I = rm.CMD_WRITE, rm.FLAG_VERIFY, rm.FLAG_REPLY, rm.FLAG_INC


class Env:
    def __init__(self, dut, seed=1, stall=0.0, max_delay=2, csr=True):
        self.dut = dut
        self.clk = dut.clk
        self.src = NCharSource(dut, "s_axis", self.clk, stall, seed)
        self.sink = NCharSink(dut, "m_axis", self.clk, 1.0 - stall, seed + 1)
        self.oth = NCharSink(dut, "m_oth", self.clk, 1.0, seed + 2)
        for name in ("tdata", "tvalid", "tlast", "tuser"):
            getattr(dut, f"s_oth_{name}").value = 0
        self.mem = Memory()
        self.axil = AxilMemory(dut, "m_axi", self.clk, self.mem, 0.3 if stall else 0.0, seed + 3)
        dut.auth_ack.value = 0
        dut.auth_ok.value = 0
        if hasattr(dut, "s_wr_tdata"):     # not on rmap_node_axil_dma
            dut.s_wr_tdata.value = 0
            dut.s_wr_tvalid.value = 0
            dut.m_rd_tready.value = 0
        if hasattr(dut, "ext_busy"):
            dut.ext_busy.value = 0
        if csr:
            self.master = AxilCsrMaster(dut, "s_axil", self.clk, random.Random(seed + 4),
                                        max_delay)
            self.csr = RmapCsrDriver(self.master)
        self.far_mem = Memory()
        self.far = TargetModel(TargetConfig(tla=FAR_TLA, key=FAR_KEY), self.far_mem)
        self.serving = False

    async def start(self):
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(self.dut, 500.0, "rmap_node_axil"))
        self.dut.rst.value = 1
        await ClockCycles(self.clk, 2)
        for _ in range(3):                  # no link character taken in reset
            await RisingEdge(self.clk)
            assert self.dut.s_axis_tready.value == 0, "s_axis_tready high in reset"
        self.dut.rst.value = 0
        await ClockCycles(self.clk, 2)
        if hasattr(self, "csr"):
            await self.csr.init()

    def serve(self):
        """Answer the node's initiator with the far-end TargetModel."""
        self.serving = True
        cocotb.start_soon(self._responder())

    async def _responder(self):
        while self.serving:
            body, end = await self.sink.recv(timeout_cycles=10**9)
            res = self.far.execute(strip_path(body), end)
            if res.reply is not None:
                self.src.send(strip_path(res.reply), EEP if res.reply_eep else EOP)

    async def errors(self, clear=True):
        e = await self.csr.rd(Rmap.CSR_ERROR)
        if clear and e:
            await self.csr.wr(Rmap.CSR_ERROR, e)
        return e


def far_cmd(code, **kw):
    return Command(code=code, tla=FAR_TLA, key=FAR_KEY, **kw)


def mem_write(mem, addr, data):
    for k, b in enumerate(data):
        mem.write(addr + k, b)


def mem_read(mem, addr, n):
    return bytes(mem.read(addr + k) for k in range(n))


def strip_path(pkt):
    """Remove leading SpaceWire path bytes (0..31), as routers would."""
    k = 0
    while k < len(pkt) and pkt[k] < 0x20:
        k += 1
    return pkt[k:]


async def run_far(env, c, shadow):
    """Run c through the registers against the far target; check the result
    against a shadow model."""
    exp = TargetModel(TargetConfig(tla=FAR_TLA, key=FAR_KEY), shadow).execute(
        c.build()[len(c.path):])
    st, err, tid, data = await env.csr.transact(c)
    assert err == 0 and not env.csr.last_abort, (c.tid, st, err)
    assert (st, tid) == (exp.status, c.tid), (c.tid, st, exp.status, tid)
    if exp.reply is not None and not (c.code & WR):
        assert data == rm.parse_reply(strip_path(exp.reply)).data, f"tid {c.tid}: read data"
    else:
        assert data == b""
    return st


# ---------------------------------------------------------------------------
# Register block
# ---------------------------------------------------------------------------

@cocotb.test()
async def registers_reset_and_map(dut):
    """ID, version, reset values, field widths, read-only and unmapped
    offsets."""
    env = Env(dut)
    await env.start()
    csr = env.csr
    assert await csr.rd(Rmap.CORE_ID) == 0x524D4150          # "RMAP"
    assert await csr.rd(Rmap.VERSION) == 0x00010200
    cap0 = await csr.rd(Rmap.CAP0)
    assert cap0 & 0xF == 0b0101, hex(cap0)                     # PIO, abort, no DMA
    assert (cap0 >> 8) & 0x1F == MAX_PATH
    assert (cap0 >> 16) & 0x7F == PARAMS.get("VERIFY_BYTES", 8)
    assert (cap0 >> 24) & 0x3F == PARAMS.get("ADDR_WIDTH", 32)
    assert await csr.rd(Rmap.CAP1) == DEPTH << 16 | DEPTH
    resets = {Rmap.CONTROL: 0, Rmap.IRQ_ENABLE: 0, Rmap.IRQ_STATUS: 0, Rmap.CSR_ERROR: 0,
              Rmap.TGT_CFG: 0xFE, Rmap.TIMEOUT: 0, Rmap.TX_LEVEL: 0, Rmap.RX_LEVEL: 0,
              Rmap.RXDATA: 0, Rmap.RXHEAD: 0, Rmap.TGT_LAST_STATUS: 0, Rmap.ACTIVE_TID: 0,
              Rmap.RSP_STATUS: 0, Rmap.RSP_TID: 0, Rmap.RSP_LEN: 0,
              Rmap.STATUS: Rmap.ST_TGT_IDLE | Rmap.ST_QUIESCENT}
    for off in range(Rmap.CMD_ADDR, Rmap.CMD_META1 + 4, 4):
        resets[off] = 0
    for off in range(Rmap.CMD_PATH0, Rmap.RSP_LEN + 4, 4):
        resets.setdefault(off, 0)
    for off in range(Rmap.INI_DONE_COUNT, 0x100, 4):
        resets[off] = 0
    for off, val in sorted(resets.items()):
        assert await csr.rd(off) == val, f"reset value at {off:#04x}"
    # The RXDATA read above was an underflow.
    assert await env.errors() == Rmap.E_RXUND

    # Writable field widths (all ones in, implemented bits out).
    widths = {Rmap.IRQ_ENABLE: 0x1FF, Rmap.TIMEOUT: 0xFFFFFFFF, Rmap.CMD_ADDR: 0xFFFFFFFF,
              Rmap.CMD_LEN: 0xFFFFFF, Rmap.CMD_META0: 0x0FFFFFFF, Rmap.CMD_META1: 0x7FFFFFFF,
              Rmap.CMD_RA0: 0xFFFFFFFF, Rmap.CMD_RA0 + 4: 0xFFFFFFFF, Rmap.CMD_RA0 + 8: 0xFFFFFFFF}
    for k in range(8):
        lanes = max(0, min(4, MAX_PATH - 4 * k))
        widths[Rmap.CMD_PATH0 + 4 * k] = (1 << (8 * lanes)) - 1
    for off, mask in widths.items():
        await csr.wr(off, 0xFFFFFFFF)
        assert await csr.rd(off) == mask, f"width at {off:#04x}"
        await csr.wr(off, 0)
    # TGT_CFG: TLA, key, mode; mode 2/3 rejected as a whole.
    await csr.wr(Rmap.TGT_CFG, 0xFFFC0000 | 0x1ABCD)
    assert await csr.rd(Rmap.TGT_CFG) == 0x1ABCD
    await csr.wr(Rmap.TGT_CFG, 0x2FFFF)
    assert await csr.rd(Rmap.TGT_CFG) == 0x1ABCD
    assert await env.errors() == Rmap.E_VALUE
    await csr.wr(Rmap.TGT_CFG, 0xFE)
    # CONTROL: only bits [3:1] here (CORE_RST has its own test).
    await csr.wr(Rmap.CONTROL, 0xFFFFFFFE)
    assert await csr.rd(Rmap.CONTROL) == 0xE
    await csr.wr(Rmap.CONTROL, 0)
    # Read-only and unmapped offsets ignore writes.
    for off in (Rmap.CORE_ID, Rmap.VERSION, Rmap.STATUS, Rmap.CAP0, Rmap.CAP1, Rmap.TX_LEVEL,
                Rmap.RX_LEVEL, Rmap.RXHEAD, Rmap.TGT_LAST_STATUS, Rmap.ACTIVE_TID,
                Rmap.RSP_STATUS, Rmap.RSP_TID, Rmap.RSP_LEN, 0x5C, 0x8C, 0x9C,
                *range(Rmap.INI_DONE_COUNT, 0x100, 4)):
        before = await csr.rd(off)
        await csr.wr(off, 0xA5A5A5A5)
        assert await csr.rd(off) == before, f"write changed {off:#04x}"
    assert await env.errors() == 0


@cocotb.test()
async def axil_strobes_ordering_exactly_once(dut):
    """All 16 write strobe patterns, AW/W in either order, stalled B and R,
    concurrent read and write, and exactly one side effect per access."""
    env = Env(dut, max_delay=0)
    await env.start()
    m, csr = env.master, env.csr
    base, new = 0x11223344, 0xAABBCCDD
    for strb in range(16):
        await m.write(Rmap.CMD_ADDR, base)
        await m.write(Rmap.CMD_ADDR, new, strb=strb)
        mask = sum(0xFF << (8 * k) for k in range(4) if strb >> k & 1)
        assert await m.read(Rmap.CMD_ADDR) == (base & ~mask) | (new & mask), strb
    for aw, w, b in ((0, 6, 0), (6, 0, 0), (3, 3, 9), (0, 0, 15), (9, 1, 4)):
        val = 0x1000 * aw + 0x10 * w + b
        await m.write(Rmap.TIMEOUT, val, aw_delay=aw, w_delay=w, b_delay=b)
        assert await m.read(Rmap.TIMEOUT, ar_delay=b, r_delay=aw + w) == val
    # A read and a write in flight together.
    t_w = cocotb.start_soon(m.write(Rmap.CMD_LEN, 0x123456, aw_delay=2, w_delay=4, b_delay=3))
    t_r = cocotb.start_soon(m.read(Rmap.TIMEOUT, ar_delay=1, r_delay=5))
    await t_w
    assert await t_r == val
    assert await m.read(Rmap.CMD_LEN) == 0x123456

    # TXDATA with a stalled B: one entry, sparse strobes keep lane order.
    await m.write(Rmap.TXDATA, 0x44332211, strb=0b0101, b_delay=12)
    assert await csr.rd(Rmap.TX_LEVEL) == 2 << 16 | 1
    await csr.wr(Rmap.ACTION, Rmap.FIFO_CLEAR)
    assert await csr.rd(Rmap.TX_LEVEL) == 0
    # WSTRB = 0 on TXDATA does nothing.
    await m.write(Rmap.TXDATA, 0x12345678, strb=0)
    assert await csr.rd(Rmap.TX_LEVEL) == 0

    # RXDATA with a stalled R: exactly one entry popped.
    await csr.setup(timeout=0)
    env.serve()

    # Writes queued behind a stalled B (allowed by AXI-Lite): with B0 held,
    # AW1/W1 are accepted into the holding registers and AW2/W2 wait against
    # back-pressure. Each TXDATA write takes effect once and in order (the
    # lane-packed bytes then go out in a write command).
    writes = ((0x44332211, 0b0001), (0x88776655, 0b0110), (0xCCBBAA99, 0b1111))
    expect = bytes([0x11, 0x66, 0x77, 0x99, 0xAA, 0xBB, 0xCC])
    dut.s_axil_bready.value = 0
    nb = [0]

    async def count_b():
        while True:
            await RisingEdge(env.clk)
            if dut.s_axil_bvalid.value == 1 and dut.s_axil_bready.value == 1:
                nb[0] += 1

    mon = cocotb.start_soon(count_b())
    for k, (data, strb) in enumerate(writes):
        dut.s_axil_awaddr.value = Rmap.TXDATA
        dut.s_axil_wdata.value = data
        dut.s_axil_wstrb.value = strb
        dut.s_axil_awvalid.value = 1
        dut.s_axil_wvalid.value = 1
        aw = w = False
        for _ in range(100):
            await RisingEdge(env.clk)
            aw = aw or dut.s_axil_awready.value == 1
            w = w or dut.s_axil_wready.value == 1
            if aw:
                dut.s_axil_awvalid.value = 0
            if w:
                dut.s_axil_wvalid.value = 0
            if aw and w:
                break
            if k == 2:                                      # AW2/W2 back-pressured
                if not dut.s_axil_bready.value:
                    assert dut.s_axil_bvalid.value == 1
                    for _ in range(12):
                        await RisingEdge(env.clk)
                        assert dut.s_axil_awready.value == 0 and dut.s_axil_wready.value == 0
                        assert dut.s_axil_bvalid.value == 1
                    assert await csr.rd(Rmap.TX_LEVEL) >> 16 == 1      # write 0 only
                    dut.s_axil_bready.value = 1             # release the B channel
        else:
            raise AssertionError(f"write {k} not accepted")
        if k == 1:
            await ClockCycles(env.clk, 5)
            assert dut.s_axil_bvalid.value == 1             # still B0
    await ClockCycles(env.clk, 20)
    dut.s_axil_bready.value = 0
    mon.cancel()
    assert nb[0] == 3, f"{nb[0]} B responses"
    assert dut.s_axil_bvalid.value == 0
    assert await csr.rd(Rmap.TX_LEVEL) >> 16 == len(expect)
    wr = far_cmd(WR | R | I, addr=0x200, length=len(expect), data=expect, tid=2)
    await csr.program(wr)
    await csr.wr(Rmap.ACTION, Rmap.START)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert (await csr.response())[:4] == (0, 0, 2, 0)
    assert mem_read(env.far_mem, 0x200, len(expect)) == expect
    mem_write(env.far_mem, 0x100, bytes(range(1, 13)))
    await csr.program(far_cmd(rm.CMD_READ_INC, addr=0x100, length=12, tid=3))
    # START with a stalled B response: one command only.
    await m.write(Rmap.ACTION, Rmap.START, b_delay=10)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.rd(Rmap.RX_LEVEL) == 12 << 16 | 3
    assert await csr.rd(Rmap.RXHEAD) == 1 << 31 | 4
    assert await m.read(Rmap.RXDATA, r_delay=12) == 0x04030201
    assert await csr.rd(Rmap.RX_LEVEL) == 8 << 16 | 2
    # A second RXDATA AR presented while the first R is stalled (allowed by
    # AXI-Lite): it waits for the R handshake and each read pops once.
    dut.s_axil_araddr.value = Rmap.RXDATA
    dut.s_axil_rready.value = 0
    dut.s_axil_arvalid.value = 1
    for _ in range(100):
        await RisingEdge(env.clk)
        if dut.s_axil_arready.value == 1:
            break
    else:
        raise AssertionError("first AR not accepted")
    for _ in range(12):                                     # AR held, R stalled
        await RisingEdge(env.clk)
        assert dut.s_axil_rvalid.value == 1 and dut.s_axil_arready.value == 0
    assert int(dut.s_axil_rdata.value) == 0x08070605
    dut.s_axil_rready.value = 1
    await RisingEdge(env.clk)
    for _ in range(100):
        await RisingEdge(env.clk)
        if dut.s_axil_arready.value == 1:
            break
    else:
        raise AssertionError("second AR not accepted")
    dut.s_axil_arvalid.value = 0
    for _ in range(100):
        await RisingEdge(env.clk)
        if dut.s_axil_rvalid.value == 1:
            break
    else:
        raise AssertionError("no second R")
    assert int(dut.s_axil_rdata.value) == 0x0C0B0A09
    dut.s_axil_rready.value = 0
    assert await csr.rd(Rmap.RX_LEVEL) == 0
    assert await env.errors() == 0
    # Third entry again, through a fresh command, for the last-entry flag.
    await csr.response()
    await csr.program(far_cmd(rm.CMD_READ_INC, addr=0x100, length=12, tid=3))
    await csr.wr(Rmap.ACTION, Rmap.START)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.rd(Rmap.RXDATA) == 0x04030201
    assert await csr.rd(Rmap.RXDATA) == 0x08070605
    assert await csr.rd(Rmap.RXHEAD) == 1 << 31 | 8 | 4      # last entry
    assert await csr.rd(Rmap.RXDATA) == 0x0C0B0A09
    assert await csr.rd(Rmap.RX_LEVEL) == 0
    assert (await csr.response())[:4] == (0, 0, 3, 12)
    assert await csr.rd(Rmap.INI_DONE_COUNT) == 3
    assert env.sink.empty()
    assert await env.errors() == 0


@cocotb.test()
async def cocotbext_axi_random_access(dut):
    """Random byte-granular register traffic from the cocotbext-axi master
    with random channel pauses, checked against a register model."""
    env = Env(dut, csr=False)
    await env.start()
    axil = AxiLiteMaster(AxiLiteBus.from_prefix(dut, "s_axil"), dut.clk, dut.rst)
    rng = random.Random(21)
    for ch in (axil.write_if.aw_channel, axil.write_if.w_channel, axil.write_if.b_channel,
               axil.read_if.ar_channel, axil.read_if.r_channel):
        ch.set_pause_generator(itertools.cycle([rng.random() < 0.4 for _ in range(97)]))
    masks = {Rmap.IRQ_ENABLE: 0x1FF, Rmap.TIMEOUT: 0xFFFFFFFF, Rmap.CMD_ADDR: 0xFFFFFFFF,
             Rmap.CMD_LEN: 0xFFFFFF, Rmap.CMD_META0: 0x0FFFFFFF, Rmap.CMD_META1: 0x7FFFFFFF,
             Rmap.CMD_RA0: 0xFFFFFFFF, Rmap.CMD_RA0 + 4: 0xFFFFFFFF,
             Rmap.CMD_RA0 + 8: 0xFFFFFFFF, Rmap.CMD_PATH0: (1 << (8 * min(4, MAX_PATH))) - 1}
    shadow = dict.fromkeys(masks, 0)
    for _ in range(400):
        off = rng.choice(list(masks))
        if rng.random() < 0.55:
            lo = rng.randrange(4)
            n = rng.randint(1, 4 - lo)
            data = bytes(rng.randrange(256) for _ in range(n))
            await axil.write(off + lo, data)
            cur = shadow[off].to_bytes(4, "little")
            cur = cur[:lo] + data + cur[lo + n:]
            shadow[off] = int.from_bytes(cur, "little") & masks[off]
        else:
            got = int.from_bytes((await axil.read(off, 4)).data, "little")
            assert got == shadow[off], (hex(off), hex(got), hex(shadow[off]))
    for off, val in shadow.items():
        assert int.from_bytes((await axil.read(off, 4)).data, "little") == val


# ---------------------------------------------------------------------------
# Initiator through the registers
# ---------------------------------------------------------------------------

async def initiator_traffic(dut, stall, seed):
    env = Env(dut, seed=seed, stall=stall, max_delay=2 if stall else 0)
    await env.start()
    await env.csr.setup(timeout=0)
    env.serve()
    shadow = Memory()
    cap = 4 * DEPTH
    lengths = sorted({0, 1, 3, 4, 5, cap - 1, cap, cap + 1, 2 * cap + 3, 300})
    rng = random.Random(seed)
    errs = 0
    n = 0
    for length in lengths:
        for code in (WR | R | I, WR | I, rm.CMD_READ_INC, rm.CMD_READ_SINGLE):
            data = bytes(rng.randrange(256) for _ in range(length))
            c = far_cmd(code, addr=0x400 + rng.randrange(16) * 4, length=length,
                        data=data, tid=0x100 + n, ila=0x77,
                        path=bytes(rng.randrange(1, 32) for _ in range(rng.randrange(MAX_PATH + 1))),
                        reply_addr=bytes(rng.randrange(1, 32) for _ in range(rng.choice([0, 3, 12]))))
            errs += await run_far(env, c, shadow) != 0
            n += 1
    for length in (0, 2, 4, 6, 8):
        c = far_cmd(rm.CMD_RMW_INC, addr=0x500, length=length,
                    data=bytes(rng.randrange(256) for _ in range(length)), tid=0x200 + length)
        errs += await run_far(env, c, shadow) != 0
        n += 1
    for length in (1, 4, 8):
        c = far_cmd(WR | V | R | I, addr=0x600, length=length,
                    data=bytes(rng.randrange(256) for _ in range(length)), tid=0x300 + length)
        errs += await run_far(env, c, shadow) != 0
        n += 1
    # Bad key: an error status, counted.
    c = far_cmd(rm.CMD_READ_INC, addr=0x400, length=4, tid=0x3FF)
    c.key ^= 1
    assert await run_far(env, c, shadow) == rm.ST_BAD_KEY
    errs += 1
    n += 1
    assert env.far_mem.data == shadow.data
    assert await env.csr.rd(Rmap.INI_DONE_COUNT) == n
    assert await env.csr.rd(Rmap.INI_ERROR_COUNT) == errs
    assert await env.csr.rd(Rmap.INI_UNEXPECTED_COUNT) == 0
    assert await env.errors() == 0


@cocotb.test()
async def initiator_commands_via_registers(dut):
    """Writes, reads, RMW and verified writes of lengths around the FIFO
    size, with paths and reply addresses, against the far-end model."""
    await initiator_traffic(dut, 0.0, 41)


@cocotb.test()
async def initiator_commands_with_backpressure(dut):
    """Same traffic with link stalls and random AXI-Lite channel delays."""
    await initiator_traffic(dut, 0.3, 43)


@cocotb.test()
async def long_streamed_transfers(dut):
    """A write and a read much longer than the FIFOs (over 64 KiB with the
    default depth): the data streams through without loss."""
    env = Env(dut, seed=5)
    await env.start()
    await env.csr.setup(timeout=0)
    env.serve()
    n = 66000 if DEPTH >= 64 else 3000
    rng = random.Random(5)
    data = bytes(rng.randrange(256) for _ in range(n))
    shadow = Memory()
    await run_far(env, far_cmd(WR | R | I, addr=0x10000, length=n, data=data, tid=1), shadow)
    assert mem_read(env.far_mem, 0x10000, n) == data
    await run_far(env, far_cmd(rm.CMD_READ_INC, addr=0x10000, length=n, tid=2), shadow)


@cocotb.test()
async def start_admission_and_errors(dut):
    """START admission, frozen descriptor, TX/RX FIFO errors, conflicting
    actions, automatic TID, CSR_ERROR W1C."""
    env = Env(dut, seed=9)
    await env.start()
    csr = env.csr
    await csr.wr(Rmap.IRQ_ENABLE, Rmap.IRQ_CSR_ERR)
    wr4 = far_cmd(WR | R | I, addr=0x40, length=4, data=b"\x01\x02\x03\x04", tid=0x11)

    # Initiator disabled.
    await csr.program(wr4)
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors(clear=False) == Rmap.E_START
    await ClockCycles(env.clk, 2)
    assert dut.irq.value == 1
    await csr.wr(Rmap.CSR_ERROR, Rmap.E_START)
    await ClockCycles(env.clk, 2)
    assert dut.irq.value == 0
    await csr.setup(timeout=0)
    # Path longer than MAX_PATH.
    if MAX_PATH < 31:
        await csr.wr(Rmap.CMD_META1, wr4.tid | (MAX_PATH + 1) << 24)
        await csr.wr(Rmap.ACTION, Rmap.START)
        assert await env.errors() == Rmap.E_START | Rmap.E_DESC
    # Preloaded bytes beyond the command length.
    await csr.program(wr4)
    await csr.push(b"\x01\x02\x03\x04\x05")
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == Rmap.E_START | Rmap.E_DESC
    await csr.program(far_cmd(rm.CMD_READ_INC, addr=0, length=4, tid=1))
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == Rmap.E_START | Rmap.E_DESC
    await csr.wr(Rmap.ACTION, Rmap.FIFO_CLEAR)
    assert await csr.rd(Rmap.TX_LEVEL) == 0
    assert env.sink.empty()
    # TX overflow (FIFO full, no command): DEPTH entries plus the byte
    # already in the output stage.
    for k in range(DEPTH + 1):
        await csr.wr(Rmap.TXDATA, k, 0x1)
    assert await env.errors() == 0
    await csr.wr(Rmap.TXDATA, 0xFF, 0x1)
    assert await env.errors() == Rmap.E_TXOVF
    assert await csr.rd(Rmap.TX_LEVEL) == (DEPTH + 1) << 16 | DEPTH
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_TX_FULL
    await csr.wr(Rmap.ACTION, Rmap.FIFO_CLEAR)
    # RX underflow.
    assert await csr.rd(Rmap.RXDATA) == 0
    assert await env.errors() == Rmap.E_RXUND
    # Conflicting actions do nothing.
    await csr.program(wr4)
    await csr.wr(Rmap.ACTION, Rmap.START | Rmap.ABORT)
    assert await env.errors() == Rmap.E_VALUE
    assert not await csr.rd(Rmap.STATUS) & Rmap.ST_BUSY

    # Busy command starved of write data.
    wr8 = far_cmd(WR | R | I, addr=0x80, length=6, data=bytes(range(6)), tid=0x22)
    await csr.program(wr8)
    await csr.push(wr8.data[:4])
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == 0
    st = await csr.rd(Rmap.STATUS)
    assert st & Rmap.ST_BUSY and not st & Rmap.ST_START_READY
    await csr.wr(Rmap.CMD_ADDR, 0xDEAD)
    await csr.wr(Rmap.TIMEOUT, 5)
    await csr.wr(Rmap.CMD_PATH0, 0x01)
    assert await env.errors() == Rmap.E_BUSY
    assert await csr.rd(Rmap.CMD_ADDR) == 0x80 and await csr.rd(Rmap.TIMEOUT) == 0
    await csr.wr(Rmap.ACTION, Rmap.FIFO_CLEAR)
    assert await env.errors() == Rmap.E_BUSY
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == Rmap.E_START
    await csr.push(bytes(range(0x10, 0x13)))                 # 3 > 2 still needed
    assert await env.errors() == Rmap.E_TXEXC
    assert (await csr.rd(Rmap.TX_LEVEL)) >> 16 == 0
    env.serve()
    await csr.push(wr8.data[4:])
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert mem_read(env.far_mem, 0x80, 6) == wr8.data
    # DONE pending: START rejected, TID not advanced.
    await csr.wr(Rmap.CONTROL, Rmap.INI_ENABLE | Rmap.TGT_ENABLE | Rmap.AUTO_TID)
    await csr.program(far_cmd(WR | I, addr=0x90, length=1, data=b"\x01"), tid=0xFFFF)
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == Rmap.E_START
    assert (await csr.rd(Rmap.CMD_META1)) & 0xFFFF == 0xFFFF
    assert (await csr.response())[:4] == (0, 0, 0x22, 0)
    # Automatic TID: uses the programmed value, then increments (wraps).
    for exp_tid in (0xFFFF, 0x0000):
        await csr.push(b"\x01")
        await csr.wr(Rmap.ACTION, Rmap.START)
        await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
        assert await csr.rd(Rmap.ACTIVE_TID) == exp_tid
        assert (await csr.response())[2] == exp_tid
    assert (await csr.rd(Rmap.CMD_META1)) & 0xFFFF == 0x0001
    await csr.wr(Rmap.CONTROL, Rmap.INI_ENABLE | Rmap.TGT_ENABLE)

    # Read data left in the RX FIFO blocks START.
    mem_write(env.far_mem, 0x200, b"\xAA\xBB\xCC\xDD\xEE")
    await csr.program(far_cmd(rm.CMD_READ_INC, addr=0x200, length=5, tid=0x33))
    await csr.wr(Rmap.ACTION, Rmap.START)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    await csr.response()
    assert not await csr.rd(Rmap.STATUS) & Rmap.ST_START_READY
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == Rmap.E_START
    assert await csr.pop() == (b"\xAA\xBB\xCC\xDD", False)
    assert await csr.pop() == (b"\xEE", True)
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_START_READY

    # CSR_ERROR W1C clears only the written bits.
    await csr.wr(Rmap.ACTION, Rmap.START | Rmap.FIFO_CLEAR)
    assert await csr.rd(Rmap.RXDATA) == 0
    assert await csr.rd(Rmap.CSR_ERROR) == Rmap.E_VALUE | Rmap.E_RXUND
    await csr.wr(Rmap.CSR_ERROR, Rmap.E_RXUND)
    assert await csr.rd(Rmap.CSR_ERROR) == Rmap.E_VALUE
    await csr.wr(Rmap.CSR_ERROR, Rmap.E_VALUE, strb=0b0010)  # wrong lane
    assert await csr.rd(Rmap.CSR_ERROR) == Rmap.E_VALUE
    await csr.wr(Rmap.CSR_ERROR, 0x1FF)
    assert await csr.rd(Rmap.CSR_ERROR) == 0


@cocotb.test()
async def mailbox_irq_and_counters(dut):
    """Response mailbox held until acknowledged, interrupt sources and
    enables, event counters, STATS_CLEAR."""
    env = Env(dut, seed=13)
    await env.start()
    csr = env.csr
    await csr.setup(timeout=0)
    env.serve()
    await csr.wr(Rmap.IRQ_ENABLE, Rmap.IRQ_DONE)
    mem_write(env.far_mem, 0x300, bytes(range(16)))
    rd = far_cmd(rm.CMD_READ_INC, addr=0x300, length=16, tid=0x44)
    await csr.program(rd)
    await csr.wr(Rmap.ACTION, Rmap.START)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    await ClockCycles(env.clk, 2)
    assert dut.irq.value == 1
    # Live RX-available source.
    assert await csr.rd(Rmap.IRQ_STATUS) == Rmap.IRQ_DONE | Rmap.IRQ_RX_AVAIL
    for _ in range(3):
        assert (await csr.response(ack=False))[:4] == (0, 0, 0x44, 16)
    await csr.wr(Rmap.IRQ_STATUS, Rmap.IRQ_RX_AVAIL)          # live: no effect
    assert await csr.rd(Rmap.IRQ_STATUS) & Rmap.IRQ_RX_AVAIL
    await csr.wr(Rmap.IRQ_STATUS, Rmap.IRQ_DONE)
    await ClockCycles(env.clk, 2)
    assert dut.irq.value == 0
    await csr.wr(Rmap.IRQ_ENABLE, Rmap.IRQ_RX_AVAIL)
    await ClockCycles(env.clk, 2)
    assert dut.irq.value == 1
    for _ in range(4):
        await csr.pop()
    await ClockCycles(env.clk, 2)
    assert dut.irq.value == 0 and await csr.rd(Rmap.IRQ_STATUS) == 0

    # TX space: live while a started command still needs data.
    n = 4 * DEPTH + 8
    wr = far_cmd(WR | R | I, addr=0x800, length=n, data=bytes(n), tid=0x45)
    await csr.program(wr)
    await csr.push(wr.data[:4 * DEPTH])
    await csr.wr(Rmap.IRQ_ENABLE, Rmap.IRQ_TX_SPACE)
    await csr.wr(Rmap.ACTION, Rmap.START)
    for _ in range(200):
        if await csr.rd(Rmap.IRQ_STATUS) & Rmap.IRQ_TX_SPACE:
            break
    else:
        raise AssertionError("TX space never reported")
    assert dut.irq.value == 1
    await csr.push(wr.data[4 * DEPTH:])
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert not await csr.rd(Rmap.IRQ_STATUS) & Rmap.IRQ_TX_SPACE
    await csr.response()

    # Initiator error and unexpected packet sources.
    await csr.wr(Rmap.IRQ_ENABLE, Rmap.IRQ_INI_ERR | Rmap.IRQ_INI_UNEXP)
    bad = far_cmd(rm.CMD_READ_INC, addr=0x300, length=4, tid=0x46)
    bad.key ^= 1
    await csr.transact(bad)
    env.src.send(rm.build_reply(far_cmd(rm.CMD_READ_INC, length=4, tid=0x999), 0,
                                bytes(4), with_path=False), EOP)
    await env.src.wait_idle()
    await ClockCycles(env.clk, 20)
    assert await csr.rd(Rmap.IRQ_STATUS) == Rmap.IRQ_INI_ERR | Rmap.IRQ_INI_UNEXP
    assert dut.irq.value == 1
    await csr.wr(Rmap.IRQ_STATUS, Rmap.IRQ_INI_ERR | Rmap.IRQ_INI_UNEXP)
    assert await csr.rd(Rmap.IRQ_STATUS) == 0
    counts = [await csr.rd(off) for off in range(Rmap.INI_DONE_COUNT, Rmap.TGT_ERROR_COUNT + 4, 4)]
    assert counts == [3, 1, 1, 0, 0, 0], counts
    # A conflicting ACTION is rejected as a whole (STATS_CLEAR included).
    await csr.wr(Rmap.ACTION, Rmap.START | Rmap.ABORT | Rmap.STATS_CLEAR)
    assert await env.errors() == Rmap.E_VALUE
    assert await csr.rd(Rmap.INI_DONE_COUNT) == 3
    # So is a refused START (DONE still set): STATS_CLEAR not executed.
    await csr.program(bad)
    await csr.wr(Rmap.ACTION, Rmap.START)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    await csr.wr(Rmap.ACTION, Rmap.START | Rmap.STATS_CLEAR)
    assert await env.errors() == Rmap.E_START
    assert await csr.rd(Rmap.INI_DONE_COUNT) == 4
    await csr.response()
    await csr.wr(Rmap.ACTION, Rmap.STATS_CLEAR)
    for off in range(Rmap.INI_DONE_COUNT, Rmap.TGT_ERROR_COUNT + 4, 4):
        assert await csr.rd(off) == 0


@cocotb.test()
async def abort_via_registers(dut):
    """ABORT a command starved of write data, one waiting for a reply and one
    whose reply fills the RX FIFO: aborted response, FIFOs cleared, EEP on
    the link, normal use afterwards."""
    env = Env(dut, seed=17)
    await env.start()
    csr = env.csr
    await csr.setup(timeout=0)
    await csr.wr(Rmap.IRQ_ENABLE, Rmap.IRQ_INI_ERR)

    # Starved write.
    wr = far_cmd(WR | R | I, addr=0x40, length=16, data=bytes(range(16)), tid=0x51)
    await csr.program(wr)
    await csr.push(wr.data[:4])
    await csr.wr(Rmap.ACTION, Rmap.START)
    await ClockCycles(env.clk, 50)
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await csr.wait_status(Rmap.ST_DONE | Rmap.ST_RECOVERING, Rmap.ST_DONE)
    assert await csr.response() == (0, 0, 0x51, 0, 1)
    body, end = await env.sink.recv()
    assert (body, end) == (wr.build()[:len(wr.header()) + 4], EEP)
    assert await csr.rd(Rmap.TX_LEVEL) == 0
    assert dut.irq.value == 1
    await csr.wr(Rmap.IRQ_STATUS, Rmap.IRQ_INI_ERR)

    # Waiting for a reply that never comes.
    rd = far_cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x52)
    await csr.program(rd)
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert (await env.sink.recv()) == (rd.build(), EOP)
    await ClockCycles(env.clk, 100)
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_BUSY
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.response() == (0, 0, 0x52, 0, 1)

    # TIMEOUT reaches the initiator: the same wait ends with a timeout error.
    await csr.wr(Rmap.TIMEOUT, 300)
    rd = far_cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x55)
    await csr.program(rd)
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert (await env.sink.recv()) == (rd.build(), EOP)
    await ClockCycles(env.clk, 250)
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_BUSY
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.response() == (0, 1, 0x55, 0, 0)
    await csr.wr(Rmap.TIMEOUT, 0)

    # Reply larger than the RX FIFO, not drained.
    env.serve()
    n = 4 * DEPTH + 40
    big = far_cmd(rm.CMD_READ_INC, addr=0x1000, length=n, tid=0x53)
    await csr.program(big)
    await csr.wr(Rmap.ACTION, Rmap.START)
    for _ in range(500):
        if (await csr.rd(Rmap.RX_LEVEL)) & 0xFFFF == DEPTH:
            break
    else:
        raise AssertionError("RX FIFO did not fill")
    await ClockCycles(env.clk, 50)
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_BUSY
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.response() == (0, 0, 0x53, 0, 1)
    assert await csr.rd(Rmap.RX_LEVEL) == 0
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_START_READY
    # ABORT while idle does nothing.
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    assert await env.errors() == 0
    assert not await csr.rd(Rmap.STATUS) & (Rmap.ST_BUSY | Rmap.ST_DONE)
    # Normal use afterwards.
    shadow = Memory()
    mem_write(shadow, 0x1000, mem_read(env.far_mem, 0x1000, 64))
    await run_far(env, far_cmd(rm.CMD_READ_INC, addr=0x1000, length=64, tid=0x54), shadow)
    assert await csr.rd(Rmap.INI_ERROR_COUNT) == 4


# ---------------------------------------------------------------------------
# Target control
# ---------------------------------------------------------------------------

async def target_exchange(env, c, end=EOP):
    """Send command c to the node's target; return its reply (or None)."""
    env.src.send(c.build(), end)
    if not c.code & R:
        await env.src.wait_idle()
        await ClockCycles(env.clk, 50)
        return None
    body, rend = await env.sink.recv()
    assert rend == EOP
    return rm.parse_reply(body)


@cocotb.test()
async def target_control_and_auth(dut):
    """Target enable gate (a disabled target makes an initiator-only node),
    TGT_CFG locking, logical address / key, both authorisation modes and
    the header fields on the hook, target counters and drop causes."""
    env = Env(dut, seed=23)
    await env.start()
    csr = env.csr
    mem = env.mem
    wr = Command(WR | R | I, addr=0x100, length=4, data=b"\x01\x02\x03\x04", tid=1)
    # Disabled after reset: an initiator-only node (5.7.1.2). The command is
    # discarded by the initiator without a reply; memory untouched.
    env.src.send(wr.build(), EOP)
    await env.src.wait_idle()
    await ClockCycles(env.clk, 50)
    assert env.sink.empty() and env.axil.writes == 0
    assert await csr.rd(Rmap.INI_UNEXPECTED_COUNT) == 1
    assert await csr.rd(Rmap.DROP_CAUSE) == rm.INI_DROP_COMMAND << 8
    assert await csr.rd(Rmap.TGT_DONE_COUNT) == 0
    # Enabled, accept-all.
    await csr.wr(Rmap.CONTROL, Rmap.TGT_ENABLE)
    assert (await target_exchange(env, wr)).status == 0
    assert mem_read(mem, 0x100, 4) == wr.data
    # Locked while enabled.
    await csr.wr(Rmap.TGT_CFG, 0x42 | 0x99 << 8)
    assert await env.errors() == Rmap.E_LOCKED
    assert await csr.rd(Rmap.TGT_CFG) == 0xFE
    await csr.wr(Rmap.CONTROL, 0)
    await csr.wr(Rmap.TGT_CFG, 0x42 | 0x99 << 8)
    await csr.wr(Rmap.CONTROL, Rmap.TGT_ENABLE)
    assert await env.errors() == 0
    new = Command(WR | R | I, addr=0x104, length=2, data=b"\xAA\xBB", tid=2, tla=0x42, key=0x99)
    assert (await target_exchange(env, new)).status == 0
    assert (await target_exchange(env, wr)).status == rm.ST_BAD_TLA
    bad_key = Command(rm.CMD_READ_INC, addr=0x100, length=4, tid=3, tla=0x42, key=0x98)
    assert (await target_exchange(env, bad_key)).status == rm.ST_BAD_KEY
    rd = Command(rm.CMD_READ_INC, addr=0x100, length=6, tid=4, tla=0x42, key=0x99)
    rep = await target_exchange(env, rd)
    assert (rep.status, rep.data) == (0, b"\x01\x02\x03\x04\xAA\xBB")

    # External authorisation (mode 1).
    await csr.wr(Rmap.CONTROL, 0)
    await csr.wr(Rmap.TGT_CFG, 0x42 | 0x99 << 8 | 1 << 16)
    await csr.wr(Rmap.CONTROL, Rmap.TGT_ENABLE)
    w2 = Command(WR | R | I, addr=0x200, length=1, data=b"\x5A", tid=5, tla=0x42, key=0x99)
    for ok in (0, 1):
        env.src.send(w2.build(), EOP)
        for _ in range(500):
            await RisingEdge(env.clk)
            if dut.auth_req.value == 1:
                break
        else:
            raise AssertionError("auth_req not raised")
        assert (int(dut.auth_instr.value), int(dut.auth_addr.value),
                int(dut.auth_len.value)) == (w2.instr, 0x200, 1)
        assert (int(dut.auth_tla.value), int(dut.auth_key.value), int(dut.auth_ila.value),
                int(dut.auth_tid.value), int(dut.auth_ext_addr.value)) == (0x42, 0x99, w2.ila,
                                                                      w2.tid, w2.ext)
        assert await csr.rd(Rmap.STATUS) & Rmap.ST_AUTH_PENDING
        dut.auth_ok.value = ok
        dut.auth_ack.value = 1
        await RisingEdge(env.clk)
        dut.auth_ack.value = 0
        body, _ = await env.sink.recv()
        assert rm.parse_reply(body).status == (0 if ok else rm.ST_NOT_AUTH)
        assert mem_read(mem, 0x200, 1) == (b"\x5A" if ok else b"\x00")
    # Disabling releases a pending authorisation request with status 10.
    w3 = Command(WR | R | I, addr=0x204, length=1, data=b"\x77", tid=6, tla=0x42, key=0x99)
    env.src.send(w3.build(), EOP)
    for _ in range(500):
        await RisingEdge(env.clk)
        if dut.auth_req.value == 1:
            break
    await csr.wr(Rmap.CONTROL, 0)
    body, _ = await env.sink.recv()
    assert rm.parse_reply(body).status == rm.ST_NOT_AUTH
    assert dut.auth_req.value == 0 and mem_read(mem, 0x204, 1) == b"\x00"

    # TGT_CFG is also locked while the disabled target is still busy (here
    # a command rejected by the disable has its status-10 reply held by a
    # stalled link).
    cfg = 0x42 | 0x99 << 8 | 1 << 16
    await csr.wr(Rmap.CONTROL, Rmap.TGT_ENABLE)
    env.sink.ready_prob = 0.0
    env.src.send(w3.build(), EOP)
    for _ in range(500):
        await RisingEdge(env.clk)
        if dut.auth_req.value == 1:
            break
    await csr.wr(Rmap.CONTROL, 0)
    await ClockCycles(env.clk, 20)
    assert not await csr.rd(Rmap.STATUS) & Rmap.ST_TGT_IDLE
    await csr.wr(Rmap.TGT_CFG, cfg ^ 1)
    assert await env.errors() == Rmap.E_LOCKED
    assert await csr.rd(Rmap.TGT_CFG) == cfg
    env.sink.ready_prob = 1.0
    body, _ = await env.sink.recv()
    assert rm.parse_reply(body).status == rm.ST_NOT_AUTH
    await csr.wait_status(Rmap.ST_TGT_IDLE, Rmap.ST_TGT_IDLE)
    await csr.wr(Rmap.TGT_CFG, cfg)
    assert await env.errors() == 0

    # Drop (header CRC error) and counters.
    await csr.wr(Rmap.CONTROL, Rmap.TGT_ENABLE)
    pkt = bytearray(rd.build())
    pkt[5] ^= 0xFF
    env.src.send(bytes(pkt), EOP)
    await env.src.wait_idle()
    await ClockCycles(env.clk, 50)
    assert await csr.rd(Rmap.TGT_LAST_STATUS) == 0x100 | rm.ST_NOT_AUTH
    assert await csr.rd(Rmap.TGT_DONE_COUNT) == 9
    assert await csr.rd(Rmap.TGT_ERROR_COUNT) == 5
    assert await csr.rd(Rmap.TGT_DROP_COUNT) == 1
    assert await csr.rd(Rmap.DROP_CAUSE) == rm.INI_DROP_COMMAND << 8 | rm.TGT_DROP_HDR_CRC
    assert await csr.rd(Rmap.IRQ_STATUS) == (Rmap.IRQ_TGT_DONE | Rmap.IRQ_TGT_ERR |
                                             Rmap.IRQ_TGT_DROP | Rmap.IRQ_INI_UNEXP)
    await csr.wr(Rmap.ACTION, Rmap.STATS_CLEAR)
    assert await csr.rd(Rmap.TGT_LAST_STATUS) == rm.ST_NOT_AUTH     # valid bit cleared
    assert await csr.rd(Rmap.TGT_DONE_COUNT) == 0
    assert await csr.rd(Rmap.DROP_CAUSE) == 0


@cocotb.test()
async def core_reset(dut):
    """CORE_RST: refused while a command is in progress; otherwise pending
    until the node is quiescent (new packets held off at the boundary);
    held reset keeps the configuration and blocks START and traffic."""
    env = Env(dut, seed=29)
    await env.start()
    csr = env.csr
    await csr.setup(tla=0x55, key=0x66, timeout=1234)
    ctrl = Rmap.INI_ENABLE | Rmap.TGT_ENABLE
    wr = far_cmd(WR | R | I, addr=0x40, length=8, data=bytes(8), tid=0x61)
    await csr.program(wr)
    await csr.wr(Rmap.ACTION, Rmap.START)
    await ClockCycles(env.clk, 20)
    await csr.wr(Rmap.CONTROL, ctrl | Rmap.CORE_RST)
    assert await env.errors() == Rmap.E_RST
    assert await csr.rd(Rmap.CONTROL) == ctrl
    # A refused CONTROL write changes nothing (enables kept).
    await csr.wr(Rmap.CONTROL, Rmap.CORE_RST)
    assert await env.errors() == Rmap.E_RST
    assert await csr.rd(Rmap.CONTROL) == ctrl
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    await env.sink.recv()
    assert (await csr.response())[4] == 1

    # Quiescent: asserted at once. FIFOs emptied, START refused, link held.
    await csr.push(b"\x01\x02")
    await csr.wr(Rmap.CONTROL, ctrl | Rmap.CORE_RST)
    assert await env.errors() == 0
    st = await csr.rd(Rmap.STATUS)
    assert st & Rmap.ST_CORE_RST and not st & Rmap.ST_START_READY
    assert await csr.rd(Rmap.TX_LEVEL) == 0
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert await env.errors() == Rmap.E_START
    rd = Command(rm.CMD_READ_INC, addr=0x0, length=4, tid=7, tla=0x55, key=0x66)
    env.src.send(rd.build(), EOP)
    await ClockCycles(env.clk, 200)
    assert env.sink.empty() and dut.s_axis_tready.value == 0
    await csr.wr(Rmap.CONTROL, ctrl)
    body, _ = await env.sink.recv()
    assert rm.parse_reply(body).status == 0
    assert await csr.rd(Rmap.TGT_CFG) == 0x55 | 0x66 << 8
    assert await csr.rd(Rmap.TIMEOUT) == 1234
    assert await csr.rd(Rmap.INI_DONE_COUNT) == 1

    # Target busy (authorisation outstanding): pending until it finishes;
    # the next packet is held off, then answered after the release.
    await csr.wr(Rmap.CONTROL, Rmap.INI_ENABLE)
    await csr.wr(Rmap.TGT_CFG, 0x55 | 0x66 << 8 | 1 << 16)
    await csr.wr(Rmap.CONTROL, ctrl)
    w = Command(WR | R | I, addr=0x10, length=4, data=b"\x0A\x0B\x0C\x0D", tid=8,
                tla=0x55, key=0x66)
    env.src.send(w.build(), EOP)
    env.src.send(rd.build(), EOP)
    for _ in range(500):
        await RisingEdge(env.clk)
        if dut.auth_req.value == 1:
            break
    else:
        raise AssertionError("auth_req not raised")
    await csr.wr(Rmap.CONTROL, ctrl | Rmap.CORE_RST)
    assert await env.errors() == 0
    assert await csr.rd(Rmap.CONTROL) & Rmap.CORE_RST
    assert not await csr.rd(Rmap.STATUS) & Rmap.ST_CORE_RST
    dut.auth_ok.value = 1
    dut.auth_ack.value = 1
    await RisingEdge(env.clk)
    dut.auth_ack.value = 0
    body, _ = await env.sink.recv()
    assert rm.parse_reply(body).status == 0
    assert mem_read(env.mem, 0x10, 4) == w.data
    await csr.wait_status(Rmap.ST_CORE_RST, Rmap.ST_CORE_RST)
    await ClockCycles(env.clk, 100)
    assert env.sink.empty() and dut.s_axis_tready.value == 0
    await csr.wr(Rmap.CONTROL, ctrl)
    # Released: the held command is accepted (authorised externally).
    for _ in range(500):
        await RisingEdge(env.clk)
        if dut.auth_req.value == 1:
            break
    else:
        raise AssertionError("auth_req not raised after release")
    dut.auth_ack.value = 1
    await RisingEdge(env.clk)
    dut.auth_ack.value = 0
    body, _ = await env.sink.recv()
    rep = rm.parse_reply(body)
    assert (rep.status, rep.data) == (0, b"\x00" * 4)
    env.serve()
    shadow = Memory()
    await run_far(env, far_cmd(WR | R | I, addr=0x80, length=3, data=b"abc", tid=0x62), shadow)


# ---------------------------------------------------------------------------
# Reply errors, and races at the clear / reset / abort boundaries
# ---------------------------------------------------------------------------

@cocotb.test()
async def reply_errors_via_registers(dut):
    """Data CRC error, truncated and oversized replies through the wrapper:
    RSP error bits, zero padding, RXHEAD framing and byte counts."""
    env = Env(dut, seed=45)
    await env.start()
    csr = env.csr
    await csr.setup(timeout=0)
    data = bytes(range(0x10, 0x16))

    async def run(c, reply):
        await csr.program(c)
        await csr.wr(Rmap.ACTION, Rmap.START)
        assert (await env.sink.recv()) == (c.build(), EOP)
        env.src.send(reply, EOP)
        rx = bytearray()
        lasts = []
        for _ in range(2000):
            got = await csr.pop()
            if got is not None:
                rx += got[0]
                if got[1]:
                    lasts.append(len(rx))
            st = await csr.rd(Rmap.STATUS)
            if st & Rmap.ST_DONE and not st & Rmap.ST_RX_AVAILABLE:
                break
        else:
            raise AssertionError("no response")
        return await csr.response(), bytes(rx), lasts

    c = far_cmd(rm.CMD_READ_INC, addr=0x10, length=6, tid=0x91)
    good = rm.build_reply(c, 0, data, with_path=False)
    bad_crc = good[:-1] + bytes([good[-1] ^ 0xFF])
    assert await run(c, bad_crc) == ((0, 2, 0x91, 6, 0), data, [6])
    c = far_cmd(rm.CMD_READ_INC, addr=0x10, length=6, tid=0x92)
    good = rm.build_reply(c, 0, data, with_path=False)
    assert await run(c, good[:12 + 2]) == ((0, 4, 0x92, 6, 0), data[:2] + bytes(4), [6])
    c = far_cmd(rm.CMD_READ_INC, addr=0x10, length=6, tid=0x93)
    big = rm.build_reply(c, 0, data + bytes(2), with_path=False)
    assert await run(c, big) == ((0, 8, 0x93, 0, 0), b"", [])
    assert await csr.rd(Rmap.INI_ERROR_COUNT) == 3
    assert await env.errors() == 0


def tx_accounting(dut):
    """(bytes the register block counts as pushed, bytes in the PIO)."""
    return int(dut.u_regs.tx_pushed.value), int(dut.g_pio.u_pio.tx_bytes.value)


@cocotb.test()
async def abort_after_reply_complete(dut):
    """ABORT after the whole reply has been received, with its last byte
    still held by a full RX FIFO: the reply is delivered normally (no byte
    dropped) once software drains, and the response is not aborted."""
    env = Env(dut, seed=37)
    await env.start()
    csr = env.csr
    await csr.setup(timeout=0)
    env.serve()
    n = 4 * DEPTH + 1
    data = bytes((7 * k + 3) & 0xFF for k in range(n))
    mem_write(env.far_mem, 0x2000, data)
    await csr.program(far_cmd(rm.CMD_READ_INC, addr=0x2000, length=n, tid=0x71))
    await csr.wr(Rmap.ACTION, Rmap.START)
    for _ in range(2000):
        if (await csr.rd(Rmap.RX_LEVEL)) & 0xFFFF == DEPTH:
            break
    else:
        raise AssertionError("RX FIFO did not fill")
    await ClockCycles(env.clk, 300)          # reply complete, last byte held
    assert env.src.idle and await csr.rd(Rmap.STATUS) & Rmap.ST_BUSY
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await ClockCycles(env.clk, 50)
    rx = bytearray()
    for _ in range(4 * n):
        got = await csr.pop()
        if got is not None:
            rx += got[0]
            if got[1]:
                break
    else:
        raise AssertionError("no last entry")
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.response() == (0, 0, 0x71, n, 0)
    assert bytes(rx) == data


@cocotb.test()
async def tx_writes_racing_abort_clear(dut):
    """TXDATA writes committed around the FIFO clear of an aborted response
    (swept cycle by cycle): the register block's byte accounting always
    matches the FIFO."""
    env = Env(dut, seed=39, max_delay=0)
    await env.start()
    csr = env.csr
    m = env.master
    await csr.setup(timeout=0)
    for off in range(12):
        wr = far_cmd(WR | R | I, addr=0x40, length=16, data=bytes(16), tid=0x80 + off)
        await csr.program(wr)
        await csr.wr(Rmap.ACTION, Rmap.START)          # starved: no data
        await ClockCycles(env.clk, 30)
        await m.write(Rmap.ACTION, Rmap.ABORT)
        await m.write(Rmap.TXDATA, 0xA5, 0x1, aw_delay=off, w_delay=off)
        for _ in range(2):
            await m.write(Rmap.TXDATA, 0x5A, 0x1)
        await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
        pushed, held = tx_accounting(dut)
        assert pushed == held, f"offset {off}: {pushed} counted, {held} in the FIFO"
        assert (await csr.response())[4] == 1
        assert (await env.sink.recv())[1] == EEP
        assert await env.errors() == 0
        await csr.wr(Rmap.ACTION, Rmap.FIFO_CLEAR)
        assert tx_accounting(dut) == (0, 0)


@cocotb.test()
async def clears_racing_events(dut):
    """STATS_CLEAR and an IRQ_STATUS W1C committed around the latch of an
    (aborted) response, swept cycle by cycle: an event in the same cycle as
    the clear wins (the counters read 1, the sticky bits stay set)."""
    env = Env(dut, seed=47, max_delay=0)
    await env.start()
    csr, m, regs = env.csr, env.master, dut.u_regs
    await csr.setup(timeout=0)
    mask = Rmap.IRQ_DONE | Rmap.IRQ_INI_ERR
    seen = set()
    for kind in ("sclr", "w1c"):
        for off in range(14):
            await csr.wr(Rmap.ACTION, Rmap.STATS_CLEAR)
            wr = far_cmd(WR | R | I, addr=0x40, length=16, data=bytes(16), tid=0x90 + off)
            await csr.program(wr)
            await csr.wr(Rmap.ACTION, Rmap.START)          # starved: no data
            await ClockCycles(env.clk, 30)
            cyc = {}

            async def watch():
                for n in range(500):
                    await RisingEdge(env.clk)
                    if regs.rsp_take.value == 1:
                        cyc["ev"] = n
                    if kind == "sclr":
                        hit = regs.do_sclr.value == 1
                    else:
                        hit = (regs.wr_go.value == 1 and
                               int(regs.aw_word.value) == Rmap.IRQ_STATUS >> 2)
                    if hit:
                        cyc["clr"] = n
                    if len(cyc) == 2:
                        return

            t = cocotb.start_soon(watch())
            await m.write(Rmap.ACTION, Rmap.ABORT)
            if kind == "sclr":
                await m.write(Rmap.ACTION, Rmap.STATS_CLEAR, aw_delay=off, w_delay=off)
            else:
                await m.write(Rmap.IRQ_STATUS, mask, aw_delay=off, w_delay=off)
            await t
            assert len(cyc) == 2, f"{kind} offset {off}: {cyc}"
            ev, clr = cyc["ev"], cyc["clr"]
            kept = ev >= clr                                # event at or after the clear
            where = (kind, off, ev, clr)
            await ClockCycles(env.clk, 5)
            if kind == "sclr":
                counts = (await csr.rd(Rmap.INI_DONE_COUNT), await csr.rd(Rmap.INI_ERROR_COUNT))
                assert counts == ((1, 1) if kept else (0, 0)), (where, counts)
            st = await csr.rd(Rmap.IRQ_STATUS) & mask
            assert st == (mask if kind == "sclr" or kept else 0), (where, st)
            if st:
                assert (await csr.response())[4] == 1, where
            assert (await env.sink.recv())[1] == EEP
            assert await env.errors() == 0
            seen.add((kind, (ev > clr) - (ev < clr)))
    assert seen == {(k, d) for k in ("sclr", "w1c") for d in (-1, 0, 1)}, seen


@cocotb.test()
async def target_events_irq_and_clears(dut):
    """Target done / error / drop interrupts, each enabled alone, cleared by
    W1C (not by a write without byte 0); STATS_CLEAR swept cycle by cycle
    against a target error, a target drop and an unexpected packet: an event
    in the same cycle as the clear counts as 1 and sets its cause."""
    env = Env(dut, seed=53, max_delay=0)
    await env.start()
    csr, m, regs = env.csr, env.master, dut.u_regs
    tla, key = 0x42, 0x99
    await csr.setup(tla=tla, key=key)
    ok = Command(rm.CMD_READ_INC, addr=0x100, length=4, tid=0x10, tla=tla, key=key)
    bad_key = Command(rm.CMD_READ_INC, addr=0x100, length=4, tid=0x11, tla=tla, key=key ^ 1)
    crc_bad = bytearray(ok.build())
    crc_bad[5] ^= 0xFF
    stray = rm.build_reply(far_cmd(rm.CMD_READ_INC, length=4, tid=0x999), 0, bytes(4),
                           with_path=False)

    async def send(pkt, reply):
        env.src.send(pkt, EOP)
        if reply:
            await env.sink.recv()
        await env.src.wait_idle()
        await ClockCycles(env.clk, 20)

    for bit, pkt, reply in [(Rmap.IRQ_TGT_DONE, ok.build(), True),
                            (Rmap.IRQ_TGT_ERR, bad_key.build(), True),
                            (Rmap.IRQ_TGT_DROP, bytes(crc_bad), False)]:
        await csr.wr(Rmap.IRQ_STATUS, 0x3F)
        await csr.wr(Rmap.IRQ_ENABLE, bit)
        await send(pkt, reply)
        assert dut.irq.value == 1, f"irq {bit:#x}"
        await m.write(Rmap.IRQ_STATUS, bit, strb=0xE)
        assert await env.errors() == 0
        await ClockCycles(env.clk, 2)
        assert dut.irq.value == 1 and await csr.rd(Rmap.IRQ_STATUS) & bit, f"irq {bit:#x}"
        await csr.wr(Rmap.IRQ_STATUS, bit)
        await ClockCycles(env.clk, 2)
        assert dut.irq.value == 0 and not await csr.rd(Rmap.IRQ_STATUS) & bit, f"irq {bit:#x}"
    await csr.wr(Rmap.IRQ_ENABLE, 0)

    races = [
        ("target error", bad_key.build(), True, regs.tgt_stat_done,
         [(Rmap.TGT_DONE_COUNT, 1), (Rmap.TGT_ERROR_COUNT, 1),
          (Rmap.TGT_LAST_STATUS, 0x100 | rm.ST_BAD_KEY)]),
        ("target drop", bytes(crc_bad), False, regs.tgt_stat_drop,
         [(Rmap.TGT_DROP_COUNT, 1), (Rmap.DROP_CAUSE, rm.TGT_DROP_HDR_CRC)]),
        ("unexpected packet", stray, False, regs.ini_stat_unexpected,
         [(Rmap.INI_UNEXPECTED_COUNT, 1), (Rmap.DROP_CAUSE, rm.INI_DROP_UNMATCHED << 8)]),
    ]
    for name, pkt, reply, ev_sig, regs_kept in races:
        seen = set()
        for off in range(120):
            await csr.wr(Rmap.ACTION, Rmap.STATS_CLEAR)
            cyc = {}

            async def watch():
                for n in range(600):
                    await RisingEdge(env.clk)
                    if ev_sig.value == 1:
                        cyc["ev"] = n
                    if regs.do_sclr.value == 1:
                        cyc["clr"] = n
                    if len(cyc) == 2:
                        return

            t = cocotb.start_soon(watch())
            env.src.send(pkt, EOP)
            await m.write(Rmap.ACTION, Rmap.STATS_CLEAR, aw_delay=off, w_delay=off)
            await t
            if reply:
                await env.sink.recv()
            await env.src.wait_idle()
            await ClockCycles(env.clk, 20)
            assert len(cyc) == 2, (name, off, cyc)
            kept = cyc["ev"] >= cyc["clr"]
            for off_reg, value in regs_kept:
                got = await csr.rd(off_reg)
                want = value if kept else (value & 0xFF if off_reg == Rmap.TGT_LAST_STATUS
                                           else 0)
                assert got == want, (name, off, cyc, hex(off_reg), got)
            seen.add((cyc["ev"] > cyc["clr"]) - (cyc["ev"] < cyc["clr"]))
            if seen == {-1, 0, 1}:
                break
        assert seen == {-1, 0, 1}, (name, seen)


@cocotb.test()
async def core_reset_vs_oth_packets(dut):
    """Non-RMAP packets starting around the CORE_RST assertion (swept cycle
    by cycle): no s_oth beat is taken while the core is in reset, and every
    packet leaves whole."""
    env = Env(dut, seed=41, max_delay=0)
    await env.start()
    csr = env.csr
    oth = NCharSource(dut, "s_oth", env.clk)
    taken_in_reset = []

    async def watch():
        while True:
            await RisingEdge(env.clk)
            if (dut.core_rst.value == 1 and dut.s_oth_tvalid.value == 1
                    and dut.s_oth_tready.value == 1):
                taken_in_reset.append(1)

    async def send_later(delay, body):
        await ClockCycles(env.clk, delay)
        oth.send(body, EOP)

    cocotb.start_soon(watch())
    ctrl = Rmap.INI_ENABLE | Rmap.TGT_ENABLE
    await csr.setup()
    for off in range(12):
        body = bytes([0x55, 0x02, off, 1, 2, 3, 4, 5])
        cocotb.start_soon(send_later(off, body))
        await csr.wr(Rmap.CONTROL, ctrl | Rmap.CORE_RST)
        await ClockCycles(env.clk, 20)
        await csr.wr(Rmap.CONTROL, ctrl)
        assert await env.sink.recv() == (body, EOP), off
        await oth.wait_idle()
    assert not taken_in_reset, "s_oth beat taken while in reset"


@cocotb.test()
async def core_reset_pending_ignores_txdata(dut):
    """TXDATA writes are ignored while CORE_RST is set, pending or active,
    so no stale preload survives the reset."""
    env = Env(dut, seed=43)
    await env.start()
    csr = env.csr
    ctrl = Rmap.INI_ENABLE | Rmap.TGT_ENABLE
    await csr.setup(tla=0x55, key=0x66)
    # Target busy (its reply held by a stalled link): CORE_RST stays pending.
    env.sink.ready_prob = 0.0
    rd = Command(rm.CMD_READ_INC, addr=0x0, length=4, tid=7, tla=0x55, key=0x66)
    env.src.send(rd.build(), EOP)
    await env.src.wait_idle()
    await ClockCycles(env.clk, 20)
    await csr.wr(Rmap.CONTROL, ctrl | Rmap.CORE_RST)
    assert not await csr.rd(Rmap.STATUS) & Rmap.ST_CORE_RST
    await csr.push(bytes(range(1, 5)))
    assert await csr.rd(Rmap.TX_LEVEL) == 0 and tx_accounting(dut) == (0, 0)
    assert await env.errors() == 0
    # Not even a TXOVF with the TX FIFO full: fill it first (reset released).
    await csr.wr(Rmap.CONTROL, ctrl)
    await csr.push(bytes(4 * csr.depth))
    await csr.wr(Rmap.CONTROL, ctrl | Rmap.CORE_RST)
    acc = tx_accounting(dut)
    await csr.push(bytes(range(1, 5)))
    assert await env.errors() == 0, "TXDATA error while CORE_RST pending"
    assert tx_accounting(dut) == acc
    env.sink.ready_prob = 1.0
    await env.sink.recv()
    await csr.wait_status(Rmap.ST_CORE_RST, Rmap.ST_CORE_RST)
    await csr.push(bytes(range(1, 5)))
    assert tx_accounting(dut) == (0, 0)
    await csr.wr(Rmap.CONTROL, ctrl)
    assert await env.errors() == 0
    env.serve()
    await run_far(env, far_cmd(rm.CMD_READ_INC, addr=0x80, length=3, tid=0x63), Memory())
