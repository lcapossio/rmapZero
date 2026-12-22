# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""rtl/rmap_node_axil_dma.v driven by its C driver (sw/rmap_dma.c and
axidmaZero's Lite driver) in co-simulation.

The driver's buffers live in an arena that the simulated AXI4 memory serves
to the DMA; every byte outside the buffer of a command must stay untouched.
"""

from __future__ import annotations

import ctypes
import random

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

import rmap_model as rm
from cocotb_rmap_driver import (ERR_ARG, ERR_BUSY, ERR_STATE, OK, PARAMS, RSP_ERR_DATA_CRC,
                                RSP_ERR_TIMEOUT, RSP_ERR_TOO_LONG, RSP_ERR_TRUNCATED, U32,
                                CDriver, expected, serve_recorded)
from cocotb_rmap_node_axil import Env, I, R, V, WR, far_cmd, strip_path
from rmap_model import EEP, EOP, Memory
from sim_models import AxiBurstMemory, AxilCsrMaster, Rmap

ERR_FAULT = -21
MAX_LEN = PARAMS.get("DMA_MAX_LEN", 4096)
DMA_CSR = 0x10000                   # the DMA registers, for the callbacks
ARENA = 0x4000
DMA_ADDR = 0x40000000               # device address of the arena
TX_OFF, RX_OFF = 0x0FF0, 0x2FE0     # both buffers cross a 4 KiB boundary
FILL = 0xA5


class SplitBus:
    def __init__(self, node, dma):
        self.node, self.dma = node, dma

    async def read(self, addr):
        return await (self.dma.read(addr - DMA_CSR) if addr >= DMA_CSR else self.node.read(addr))

    async def write(self, addr, data, strb=0xF):
        if addr >= DMA_CSR:
            return await self.dma.write(addr - DMA_CSR, data, strb)
        return await self.node.write(addr, data, strb)


class DmaDriver(CDriver):
    def __init__(self, env, stall, latency):
        env.master = SplitBus(env.master, AxilCsrMaster(env.dut, "s_dma", env.clk, max_delay=0))
        super().__init__(env)
        raw = (ctypes.c_uint8 * (ARENA + 0x1000))()
        skip = -ctypes.addressof(raw) % 0x1000
        self.arena = (ctypes.c_uint8 * ARENA).from_buffer(raw, skip)
        self.addr = ctypes.addressof(self.arena)
        self.axi = AxiBurstMemory(env.dut, "m_dma", env.clk, self.arena, DMA_ADDR, stall, latency)
        self.lib.cosim_dma_set_base.argtypes = [ctypes.c_uint64]
        self.lib.cosim_dma_set_base((self.addr - DMA_ADDR) % 2**64)

    def ptr(self, off):
        return ctypes.cast(self.addr + off, ctypes.POINTER(ctypes.c_uint8))

    async def dma_start(self, c, tx=None, rx_cap=None, tx_off=TX_OFF, rx_off=RX_OFF):
        hdr, path, ra = self._cmd(c)
        tx = self._data(c) if tx is None else tx
        rmw = c.code & 0xF == rm.CMD_RMW_INC
        need = c.length // 2 if rmw else 0 if c.code & WR else c.length
        self.rx_size = (need + 3) & ~3
        self.arena[:] = bytes([FILL]) * ARENA
        self.arena[tx_off:tx_off + len(tx)] = tx
        self.before = bytes(self.arena)
        cap = self.rx_size if rx_cap is None else rx_cap
        self._keep = (hdr, path, ra)
        return await self.call("cosim_dma_start", hdr, path, ra, self.ptr(tx_off) if tx else None,
                               len(tx), self.ptr(rx_off) if cap else None, cap)

    async def dma_poll(self, max_polls=20000):
        """(rc, rsp, reply data); checks that only the read buffer changed."""
        rsp = (U32 * 5)()
        rc = await self.call("cosim_dma_poll", rsp, max_polls)
        got = await self.call("cosim_dma_rx_count")
        now = bytes(self.arena)
        assert now[:RX_OFF] == self.before[:RX_OFF], "written below the buffer"
        end = RX_OFF + self.rx_size
        assert now[end:] == self.before[end:], "written past the buffer"
        assert got <= self.rx_size
        if rc and not got:
            assert not any(now[RX_OFF:end]) or now[RX_OFF:end] == bytes([FILL]) * self.rx_size
        return rc, tuple(rsp), now[RX_OFF:RX_OFF + got]

    async def run(self, c):
        rc = await self.dma_start(c)
        assert rc == OK, rc
        return await self.dma_poll()


async def setup(dut, seed=1, stall=0.0, latency=0, timeout=0):
    env = Env(dut, seed=seed, stall=stall, max_delay=0)
    drv = DmaDriver(env, stall, latency)
    dut.s_dma_awvalid.value = 0
    await env.start()
    rc, _ = await drv.init()
    assert rc == OK
    max_len = U32()
    assert await drv.call("cosim_dma_init", DMA_CSR, ctypes.byref(max_len)) == OK
    assert max_len.value == MAX_LEN
    assert await drv.call("cosim_set_timeout", timeout) == OK
    await drv.call("cosim_set_enables", 1, 1, 0)
    serve_recorded(env)
    return env, drv


def rand_cmd(rng, tid, lengths=(0, 1, 2, 3, 4, 7, 64, 250)):
    code = rng.choice([WR | R | I, WR | I, rm.CMD_READ_INC, rm.CMD_READ_INC, rm.CMD_RMW_INC,
                       WR | V | R | I])
    if code == rm.CMD_RMW_INC:
        length = rng.choice([0, 2, 4, 6, 8])
    elif code & V and code & WR:
        length = rng.choice([1, 4, 8])
    else:
        length = rng.choice(lengths)
    return far_cmd(code, addr=0x100 + 4 * rng.randrange(8), length=length, tid=tid,
                   data=bytes(rng.randrange(256) for _ in range(length)))


async def check(drv, c, shadow):
    """One command, checked against the shadow target."""
    exp = expected(c, shadow)
    rc, (st, err, ab, tid, ln), data = await drv.run(c)
    assert (rc, st, err, ab, tid) == (1, exp.status, 0, 0, c.tid), (c, rc, st, err, ab, tid)
    want = b"" if exp.reply is None or c.code & WR else rm.parse_reply(strip_path(exp.reply)).data
    assert data == want and ln == len(want), (c.tid, data, want)


@cocotb.test()
async def probe_and_arguments(dut):
    env, drv = await setup(dut)
    cap0 = await env.csr.rd(Rmap.CAP0)
    assert cap0 & 0xF == 0b1110         # DMA, abort, external streams
    assert not await env.csr.rd(Rmap.STATUS) & Rmap.ST_DMA_BUSY
    rd = far_cmd(rm.CMD_READ_INC, addr=0x100, length=8, tid=1)
    wr = far_cmd(WR | R | I, addr=0x100, length=8, data=bytes(8), tid=1)
    big = far_cmd(rm.CMD_READ_INC, addr=0x100, length=MAX_LEN + 1, tid=1)
    assert await drv.dma_start(big) == ERR_ARG
    assert await drv.dma_start(rd, rx_cap=4) == ERR_ARG
    assert await drv.dma_start(rd, rx_cap=0) == ERR_ARG
    assert await drv.dma_start(rd, rx_off=RX_OFF + 2) == ERR_ARG
    assert await drv.dma_start(wr, tx=bytes(7)) == ERR_ARG
    assert await drv.dma_start(wr, tx_off=TX_OFF + 1) == ERR_ARG
    assert await drv.dma_start(rd, tx=bytes(8)) == ERR_ARG
    rsp = (U32 * 5)()
    assert await drv.call("cosim_dma_poll", rsp, 1) == ERR_STATE
    assert await drv.call("cosim_dma_abort") == ERR_STATE
    assert not env.sent and not drv.axi.bursts
    assert await drv.dma_start(rd) == OK
    assert await drv.dma_start(rd) == ERR_BUSY
    assert (await drv.dma_poll())[0] == 1


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.3])
async def random_traffic(dut, stall):
    env, drv = await setup(dut, seed=21, stall=stall, latency=5)
    shadow, rng = Memory(), random.Random(21)
    for n in range(50):
        await check(drv, rand_cmd(rng, n), shadow)
    for n, code in enumerate((WR | R | I, rm.CMD_READ_INC), 50):
        await check(drv, far_cmd(code, addr=0x100, length=MAX_LEN, tid=n,
                                 data=bytes(rng.randrange(256) for _ in range(MAX_LEN))), shadow)
    assert env.far_mem.data == shadow.data
    assert max(b[2] for b in drv.axi.bursts) == PARAMS.get("DMA_MAX_BURST", 16)


@cocotb.test()
async def abort_anywhere(dut):
    """Abort at random points of random commands; the command after each
    gets its own data."""
    env, drv = await setup(dut, seed=23, stall=0.2, latency=3)
    rng = random.Random(23)
    aborted = {}
    for n in range(0, 160, 2):
        c = rand_cmd(rng, n, lengths=(1, 2, 5, 40, 250))
        assert await drv.dma_start(c) == OK
        await ClockCycles(env.clk, rng.randrange(1, 60 + 6 * c.length))
        await drv.call("cosim_dma_abort")
        rc, (st, err, ab, tid, ln), data = await drv.dma_poll()
        assert (rc, err, tid) == (1, 0, n)
        assert not (ab and data)
        key = (bool(c.code & WR), bool(ab))
        aborted[key] = aborted.get(key, 0) + 1
        # A late write may still reach the target: settle, then compare.
        await ClockCycles(env.clk, 200)
        shadow = Memory()
        shadow.data.update(env.far_mem.data)
        await check(drv, rand_cmd(rng, n + 1), shadow)
    dut._log.info("aborts (write, aborted): %s", aborted)
    assert aborted.get((True, True), 0) > 5 and aborted.get((False, True), 0) > 5


@cocotb.test()
async def abort_with_link_stalled(dut):
    """Abort before the initiator took any write byte, and in the middle of
    a reply."""
    env, drv = await setup(dut, seed=25)
    env.sink.ready_prob = 0.0
    wr = far_cmd(WR | R | I, addr=0x40, length=64, data=bytes(range(64)), tid=1)
    assert await drv.dma_start(wr) == OK
    await ClockCycles(env.clk, 200)
    await drv.call("cosim_dma_abort")
    env.sink.ready_prob = 1.0
    rc, rsp, _ = await drv.dma_poll()
    assert rc == 1 and rsp[2] == 1
    shadow = Memory()
    await check(drv, far_cmd(WR | R | I, addr=0x40, length=5, data=b"hello", tid=2), shadow)

    whole = []

    def cut(body, end):
        whole.append((body, end))
        return body[:30], None              # no end of packet yet

    env.corrupt = cut
    rd = far_cmd(rm.CMD_READ_INC, addr=0x40, length=64, tid=3)
    assert await drv.dma_start(rd) == OK
    await ClockCycles(env.clk, 600)
    await drv.call("cosim_dma_abort")
    await ClockCycles(env.clk, 50)
    env.src.send(whole[0][0][30:], whole[0][1])
    env.corrupt = None
    rc, rsp, data = await drv.dma_poll()
    assert rc == 1 and rsp[2] == 1 and data == b""
    await check(drv, far_cmd(rm.CMD_READ_INC, addr=0x40, length=5, tid=4), shadow)


@cocotb.test()
async def bad_replies(dut):
    """Replies whose data must be discarded, error replies without data, and
    no reply at all."""
    env, drv = await setup(dut, seed=27, timeout=3000)
    shadow = Memory()
    await check(drv, far_cmd(WR | R | I, addr=0x80, length=32, data=bytes(range(1, 33)), tid=0),
                shadow)

    def flip(body, end):
        return body[:-1] + bytes([body[-1] ^ 0x40]), end

    cases = [(flip, RSP_ERR_DATA_CRC), (lambda b, e: (b[:-9], EOP), RSP_ERR_TRUNCATED),
             (lambda b, e: (b[:-9], EEP), RSP_ERR_TRUNCATED),
             (lambda b, e: (b + b"\x01\x02", e), RSP_ERR_TOO_LONG)]
    tid = 1
    for corrupt, want in cases:
        env.corrupt = corrupt
        rc, (_, err, ab, _, _), data = await drv.run(
            far_cmd(rm.CMD_READ_INC, addr=0x80, length=32, tid=tid))
        assert rc == 1 and err & want and not ab and data == b"", (want, rc, err)
        assert bytes(drv.arena[RX_OFF:RX_OFF + 32]) == bytes(32), "bad data left in the buffer"
        env.corrupt = None
        await check(drv, far_cmd(rm.CMD_READ_INC, addr=0x80, length=32, tid=tid + 1), shadow)
        tid += 2
    bad_key = far_cmd(rm.CMD_READ_INC, addr=0x80, length=32, tid=tid)
    bad_key.key ^= 0xFF
    rc, rsp, data = await drv.run(bad_key)
    assert (rc, rsp[0], rsp[1], data) == (1, 3, 0, b"")
    await check(drv, far_cmd(rm.CMD_READ_INC, addr=0x80, length=32, tid=tid + 1), shadow)

    env.far.execute, real = (lambda body, end: real(body[:4], end)), env.far.execute    # dropped
    rc, rsp, data = await drv.run(far_cmd(rm.CMD_READ_INC, addr=0x80, length=32, tid=tid + 2))
    assert (rc, rsp[1], data) == (1, RSP_ERR_TIMEOUT, b"")
    env.far.execute = real
    await check(drv, far_cmd(rm.CMD_READ_INC, addr=0x80, length=32, tid=tid + 3), shadow)


@cocotb.test()
async def memory_faults(dut):
    """A bus error on the DMA's reads or writes, early or late in the
    transfer: the command ends, and the next ones work."""
    env, drv = await setup(dut, seed=29, stall=0.1, latency=4)
    rng, tid = random.Random(29), 0
    size = min(MAX_LEN, 240)
    for off in (0, 4, size // 2 & ~3, size - 4):
        for code, base in ((WR | R | I, TX_OFF), (rm.CMD_READ_INC, RX_OFF)):
            drv.axi.err = {DMA_ADDR + base + off}
            c = far_cmd(code, addr=0x100, length=size, tid=tid,
                        data=bytes(rng.randrange(256) for _ in range(size)))
            rc, rsp, data = await drv.run(c)
            assert (rc, data) == (ERR_FAULT, b""), (off, code, rc, rsp)
            info = (U32 * 2)()
            await drv.call("cosim_dma_error", info)
            assert info[1] == 2, "SLVERR not reported"
            drv.axi.err = set()
            shadow = Memory()
            await ClockCycles(env.clk, 400)
            shadow.data.update(env.far_mem.data)
            for _ in range(3):
                tid += 1
                await check(drv, rand_cmd(rng, tid, lengths=(1, 6, 64)), shadow)
            tid += 1


@cocotb.test()
async def start_waits_for_the_packets(dut):
    """STATUS.DMA_BUSY holds off START while the rest of an aborted write is
    being dropped, and START works once it is over."""
    env, drv = await setup(dut, seed=31, latency=40)
    env.sink.ready_prob = 0.0
    size = min(MAX_LEN, 1024)
    assert await drv.dma_start(far_cmd(WR | R | I, addr=0x40, length=size,
                                       data=bytes(size), tid=1)) == OK
    await ClockCycles(env.clk, 60)
    await drv.call("cosim_dma_abort")
    env.sink.ready_prob = 1.0
    await env.csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    st = await env.csr.rd(Rmap.STATUS)
    assert st & Rmap.ST_DMA_BUSY and not st & Rmap.ST_START_READY
    rc, rsp, _ = await drv.dma_poll()
    assert rc == 1 and rsp[2] == 1
    st = await env.csr.rd(Rmap.STATUS)
    assert not st & Rmap.ST_DMA_BUSY and st & Rmap.ST_START_READY
    await check(drv, far_cmd(WR | R | I, addr=0x40, length=9, data=b"123456789", tid=2), Memory())


@cocotb.test()
async def poll_budget_and_rate(dut):
    """transact's timeout path, then the data rate of whole-size commands with
    an unlimited link (1 byte per clock) and 20 clocks of memory latency."""
    env, drv = await setup(dut, seed=33, latency=20)
    env.far.execute, real = (lambda body, end: real(body[:4], end)), env.far.execute
    assert await drv.dma_start(far_cmd(rm.CMD_READ_INC, addr=0, length=8, tid=1)) == OK
    assert (await drv.dma_poll(max_polls=20))[0] == 0
    await drv.call("cosim_dma_abort")
    rc, rsp, _ = await drv.dma_poll()
    assert rc == 1 and rsp[2] == 1
    env.far.execute = real
    shadow = Memory()
    for tid, code in ((2, WR | R | I), (3, rm.CMD_READ_INC)):
        c = far_cmd(code, addr=0x100, length=MAX_LEN, tid=tid, data=bytes(MAX_LEN))
        t0 = get_sim_time("ns")
        await check(drv, c, shadow)
        clocks = (get_sim_time("ns") - t0) / 10
        dut._log.info("%s of %d bytes: %.0f clocks, %.2f bytes/clock",
                      "write" if code & WR else "read", MAX_LEN, clocks, MAX_LEN / clocks)
