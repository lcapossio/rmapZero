# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""C driver (sw/rmap_node.c) co-simulated against rmap_node_axil.

The driver is built as a shared library (tests/test_sim.py, $DRIVER_LIB)
with tests/cosim_port.h: each register access calls back into Python, which
runs it on the simulated AXI-Lite bus. C calls run in cocotb bridge threads,
so the driver code executes unmodified against the RTL.
"""

from __future__ import annotations

import ctypes
import os
import random

import cocotb
from cocotb._bridge import bridge, resume
from cocotb.triggers import ClockCycles, RisingEdge

import rmap_model as rm
from cocotb_rmap_node_axil import (DEPTH, FAR_KEY, FAR_TLA, MAX_PATH, PARAMS, Env, I, R, V, WR,
                                   far_cmd, strip_path)
from rmap_model import EEP, EOP, Memory, TargetConfig, TargetModel
from sim_models import Rmap

PIO = PARAMS.get("PIO_ENABLE", 1) == 1

OK, ERR_ID, ERR_ARG, ERR_MODE, ERR_BUSY, ERR_START, ERR_TIMEOUT, ERR_RXOVF, ERR_LOCKED, \
    ERR_STATE = 0, -1, -2, -3, -4, -5, -6, -7, -8, -9
RSP_ERR_TIMEOUT = 1
RSP_ERR_DATA_CRC, RSP_ERR_TRUNCATED, RSP_ERR_TOO_LONG = 2, 4, 8

U32 = ctypes.c_uint32
RD_FN = ctypes.CFUNCTYPE(U32, U32)
WR_FN = ctypes.CFUNCTYPE(None, U32, U32, U32)


class CDriver:
    """The C driver behind ctypes; every call runs in a bridge thread."""

    def __init__(self, env):
        self.env = env
        self.lib = ctypes.CDLL(os.environ["DRIVER_LIB"])
        self.errors = []
        self.fake_id = False
        self.tx_strobes = set()
        m = env.master

        def rd(off):
            try:
                if self.fake_id and off == Rmap.CORE_ID:
                    return 0x12345678
                return resume(m.read)(off)
            except BaseException as e:      # ctypes would swallow it
                self.errors.append(e)
                return 0

        def wr(off, val, strb):
            try:
                if off == Rmap.TXDATA:
                    self.tx_strobes.add(strb)
                resume(m.write)(off, val, strb)
            except BaseException as e:
                self.errors.append(e)

        self._cbs = (RD_FN(rd), WR_FN(wr))  # keep the callbacks alive
        self.lib.cosim_set_io(*self._cbs)

    async def call(self, name, *args):
        fn = getattr(self.lib, name)

        def run():
            return fn(*args)

        rc = await bridge(run)()
        if self.errors:
            raise self.errors[0]
        return rc

    async def init(self):
        caps = (U32 * 6)()
        rc = await self.call("cosim_init", caps)
        return rc, list(caps)

    @staticmethod
    def _cmd(c):
        hdr = (U32 * 10)(c.code, c.tla, c.key, c.ila, c.tid, c.ext, c.addr, c.length,
                         len(c.path), len(c.reply_addr))
        return hdr, bytes(c.path) or None, bytes(c.reply_addr) or None

    @staticmethod
    def _data(c):
        return c.data[:c.length] if rm.carries_data(c.code) else b""

    async def transact(self, c, rx_cap=None, max_polls=0, tx=None):
        """(rc, (status, err, aborted, tid, len), rx bytes)."""
        hdr, path, ra = self._cmd(c)
        tx = self._data(c) if tx is None else tx
        if rx_cap is None:
            rx_cap = c.length if PIO and not (c.code & WR) else 0
        rx = (ctypes.c_uint8 * max(rx_cap, 1))()
        rsp = (U32 * 5)()
        rc = await self.call("cosim_transact", hdr, path, ra, tx or None, len(tx),
                             rx if rx_cap else None, rx_cap, rsp, max_polls)
        got = await self.call("cosim_rx_count")
        self.last_rx = bytes(rx[:rx_cap])
        return rc, tuple(rsp), bytes(rx[:got])

    async def start(self, c, rx_buf=None):
        hdr, path, ra = self._cmd(c)
        tx = self._data(c)
        self._keep = (hdr, path, ra, tx, rx_buf)      # buffers live until done
        return await self.call("cosim_start", hdr, path, ra, tx or None, len(tx),
                               rx_buf, len(rx_buf) if rx_buf is not None else 0)

    async def poll(self):
        rsp = (U32 * 5)()
        rc = await self.call("cosim_poll", rsp)
        return rc, tuple(rsp)

    async def counters(self):
        out = (U32 * 8)()
        await self.call("cosim_counters", out)
        return list(out)


async def setup(dut, seed=1, serve=True, timeout=0):
    env = Env(dut, seed=seed, max_delay=0)
    await env.start()
    drv = CDriver(env)
    rc, caps = await drv.init()
    assert rc == OK, rc
    assert await drv.call("cosim_target_config", 0xFE, 0x00, 0, 100) == OK
    assert await drv.call("cosim_set_timeout", timeout) == OK
    await drv.call("cosim_set_enables", 1, 1, 0)
    if serve:
        serve_recorded(env)
    return env, drv


def serve_recorded(env):
    """Like Env.serve(), recording each command packet as sent (path
    included) in env.sent. env.corrupt, when set, maps each reply
    (body, end) before it is sent."""
    env.sent = []
    env.corrupt = None

    async def responder():
        while True:
            body, end = await env.sink.recv(timeout_cycles=10**9)
            env.sent.append((body, end))
            res = env.far.execute(strip_path(body), end)
            if res.reply is not None:
                rep = (strip_path(res.reply), EEP if res.reply_eep else EOP)
                if env.corrupt is not None:
                    rep = env.corrupt(*rep)
                env.src.send(*rep)

    cocotb.start_soon(responder())


def expected(c, shadow):
    return TargetModel(TargetConfig(tla=FAR_TLA, key=FAR_KEY), shadow).execute(
        c.build()[len(c.path):])


async def check_cmd(drv, c, shadow):
    """Run c through the C driver; check the packet sent byte for byte, and
    status and read data against the shadow target model."""
    exp = expected(c, shadow)
    rc, rsp, data = await drv.transact(c)
    assert drv.env.sent[-1] == (c.build(), EOP), f"tid {c.tid:#x}: command packet"
    st, err, ab, tid, ln = rsp
    assert rc == OK and err == 0 and not ab, (c.tid, rc, rsp)
    assert (st, tid) == (exp.status, c.tid), (c.tid, st, exp.status)
    if exp.reply is not None and not (c.code & WR):
        assert data == rm.parse_reply(strip_path(exp.reply)).data, f"tid {c.tid:#x}: read data"
    else:
        assert data == b"" and ln == 0
    return st


@cocotb.test(skip=not PIO)
async def driver_probe_and_config(dut):
    """Probe (ID, version, capabilities, a wrong ID refused), target
    configuration and its refusals, enables, timeout, counters."""
    env = Env(dut, max_delay=0)
    await env.start()
    drv = CDriver(env)
    drv.fake_id = True
    assert (await drv.init())[0] == ERR_ID
    drv.fake_id = False
    rc, caps = await drv.init()
    assert rc == OK
    version, cap0, pio, tx_depth, rx_depth, max_path = caps
    assert version == 0x00010200 and pio == 1 and cap0 & 1
    assert (tx_depth, rx_depth, max_path) == (DEPTH, DEPTH, MAX_PATH)
    csr = env.csr
    await drv.call("cosim_set_enables", 1, 1, 0)
    assert await drv.call("cosim_target_config", 0x42, 0x99, 1, 100) == OK
    assert await csr.rd(Rmap.TGT_CFG) == 0x42 | 0x99 << 8 | 1 << 16
    assert await csr.rd(Rmap.CONTROL) == Rmap.INI_ENABLE    # target left disabled
    assert await drv.call("cosim_target_config", 0x42, 0x99, 2, 100) == ERR_ARG
    await drv.call("cosim_set_enables", 1, 1, 1)
    assert await csr.rd(Rmap.CONTROL) == Rmap.INI_ENABLE | Rmap.TGT_ENABLE | Rmap.AUTO_TID
    assert await drv.call("cosim_set_timeout", 1234) == OK
    assert await csr.rd(Rmap.TIMEOUT) == 1234
    assert await drv.counters() == [0] * 8
    assert await drv.call("cosim_target_last_status") == -1
    assert await drv.call("cosim_poll", (U32 * 5)()) == ERR_STATE      # nothing started
    assert await drv.call("cosim_abort") == ERR_STATE
    assert await env.errors() == 0


@cocotb.test(skip=not PIO)
async def driver_commands(dut):
    """Every command kind through the C driver: lengths around the FIFO size
    (1..3-byte tails), paths and reply addresses of every size, RMW, verified
    writes, an error status; data, statuses and counters checked."""
    env, drv = await setup(dut, seed=51)
    shadow = Memory()
    rng = random.Random(51)
    cap = 4 * DEPTH
    lengths = sorted({0, 1, 2, 3, 4, 5, 6, 7, cap - 1, cap, cap + 1, cap + 2, cap + 3, 2 * cap + 3})
    n = errs = 0
    for length in lengths:
        for code in (WR | R | I, WR | I, rm.CMD_READ_INC, rm.CMD_READ_SINGLE):
            c = far_cmd(code, addr=0x400 + rng.randrange(16) * 4, length=length,
                        data=bytes(rng.randrange(256) for _ in range(length)), tid=0x100 + n,
                        ila=0x77, ext=0,
                        path=bytes(rng.randrange(1, 32) for _ in range(rng.randrange(MAX_PATH + 1))),
                        reply_addr=bytes(rng.randrange(1, 32)
                                         for _ in range(rng.choice([0, 1, 3, 4, 5, 8, 12]))))
            errs += await check_cmd(drv, c, shadow) != 0
            n += 1
    for length in (0, 2, 4, 6, 8):
        c = far_cmd(rm.CMD_RMW_INC, addr=0x500, length=length,
                    data=bytes(rng.randrange(256) for _ in range(length)), tid=0x200 + length)
        errs += await check_cmd(drv, c, shadow) != 0
        n += 1
    for length in (1, 3, 8):
        c = far_cmd(WR | V | R | I, addr=0x600, length=length,
                    data=bytes(rng.randrange(256) for _ in range(length)), tid=0x300 + length)
        errs += await check_cmd(drv, c, shadow) != 0
        n += 1
    c = far_cmd(rm.CMD_READ_INC, addr=0x400, length=4, tid=0x3FF)
    c.key ^= 1
    assert await check_cmd(drv, c, shadow) == rm.ST_BAD_KEY
    errs += 1
    n += 1
    assert env.far_mem.data == shadow.data
    assert await drv.counters() == [n, errs, 0, 0, 0, 0, 0, 0]
    # Tails went out as 16- and 8-bit writes (lane 0 first), words as 32-bit.
    assert drv.tx_strobes == {0xF, 0x3, 0x1}, drv.tx_strobes
    assert await env.errors() == 0
    await drv.call("cosim_clear_counters")
    assert await drv.counters() == [0] * 8


@cocotb.test(skip=not PIO)
async def driver_rx_overflow_and_errors(dut):
    """Reply data larger than the buffer (excess dropped, ERR_RXOVF, next
    command fine); argument checks; START refused by the core."""
    env, drv = await setup(dut, seed=53)
    data = bytes(range(40))
    for k, b in enumerate(data):
        env.far_mem.write(0x100 + k, b)
    rd = far_cmd(rm.CMD_READ_INC, addr=0x100, length=40, tid=0x11)
    rc, rsp, got = await drv.transact(rd, rx_cap=10)
    assert rc == ERR_RXOVF and rsp[4] == 40 and got == data[:10], (rc, rsp)
    assert await drv.call("cosim_rx_dropped") == 30
    rc, rsp, got = await drv.transact(far_cmd(rm.CMD_READ_INC, addr=0x100, length=40, tid=0x12))
    assert rc == OK and got == data
    # Argument checks (nothing reaches the core).
    wr = far_cmd(WR | R | I, addr=0x0, length=4, data=bytes(4), tid=0x13)
    assert (await drv.transact(wr, tx=bytes(3)))[0] == ERR_ARG          # wrong data length
    long_path = far_cmd(rm.CMD_READ_INC, length=4, tid=0x14, path=bytes([1]) * (MAX_PATH + 1))
    assert (await drv.transact(long_path))[0] == ERR_ARG
    ra13 = far_cmd(rm.CMD_READ_INC, length=4, tid=0x15, reply_addr=bytes([1]) * 13)
    assert (await drv.transact(ra13))[0] == ERR_ARG
    # START refused (initiator disabled): reported with the CSR_ERROR flags.
    await drv.call("cosim_set_enables", 0, 1, 0)
    assert (await drv.transact(wr))[0] == ERR_START
    assert await drv.call("cosim_last_csr_error") & Rmap.E_START
    assert await env.csr.rd(Rmap.TX_LEVEL) == 0                       # preload cleared
    await drv.call("cosim_set_enables", 1, 1, 0)
    assert (await drv.transact(wr))[0] == OK
    assert await env.errors() == 0


@cocotb.test(skip=not PIO)
async def driver_discards_bad_read_data(dut):
    """Read / RMW reply data with a data CRC error, cut short or followed by
    extra characters is discarded: the buffer is zeroed and rx_count is 0
    (5.4.3.12, 5.5.3.13). Drop causes are read with the counters."""
    env, drv = await setup(dut, seed=57)
    data = bytes(range(0x30, 0x40))
    for k, b in enumerate(data):
        env.far_mem.write(0x200 + k, b)
    rd = far_cmd(rm.CMD_READ_INC, addr=0x200, length=16, tid=0x31)
    cases = [
        ("data CRC", lambda b, e: (b[:-1] + bytes([b[-1] ^ 0x10]), e), RSP_ERR_DATA_CRC),
        ("truncated", lambda b, e: (b[:-6], EOP), RSP_ERR_TRUNCATED),
        ("EEP in data", lambda b, e: (b[:-3], EEP), RSP_ERR_TRUNCATED),
        ("too long", lambda b, e: (b + b"\x00", e), RSP_ERR_TOO_LONG),
    ]
    for name, fn, err in cases:
        env.corrupt = fn
        rc, rsp, got = await drv.transact(rd)
        assert rc == OK and rsp[1] == err and not rsp[2], (name, rc, rsp)
        assert got == b"" and drv.last_rx == bytes(16), (name, drv.last_rx.hex())
    rmw = far_cmd(rm.CMD_RMW_INC, addr=0x204, length=4, data=b"\x00\x00\x00\x00", tid=0x32)
    env.corrupt = cases[0][1]
    rc, rsp, got = await drv.transact(rmw)
    assert rc == OK and rsp[1] == RSP_ERR_DATA_CRC and got == b"", (rc, rsp)
    assert drv.last_rx == bytes(4)
    env.corrupt = None
    rc, rsp, got = await drv.transact(rd)
    assert rc == OK and rsp[1] == 0 and got == data, (rc, rsp)
    # A reply matching no command, then a header-CRC error at the target.
    env.src.send(strip_path(rm.build_reply(rd, 0, data)), EOP)
    bad = rm.Command(code=rm.CMD_READ_INC, tla=0xFE, key=0x00, length=4, tid=0x33).build()
    env.src.send(bad[:-1] + bytes([bad[-1] ^ 1]), EOP)          # header CRC
    await env.src.wait_idle()
    await ClockCycles(env.clk, 50)
    cnt = await drv.counters()
    assert cnt[6:8] == [rm.TGT_DROP_HDR_CRC, rm.INI_DROP_UNMATCHED], cnt
    assert await env.errors() == 0


@cocotb.test(skip=not PIO)
async def driver_timeouts_and_abort(dut):
    """The core's reply timeout (rsp.err); the driver's poll budget (abort,
    ERR_TIMEOUT, aborted response); start/poll/abort by hand on a command
    stalled mid-packet; ERR_BUSY while active."""
    env, drv = await setup(dut, seed=55, serve=False, timeout=300)
    rd = far_cmd(rm.CMD_READ_INC, addr=0x0, length=4, tid=0x21)
    rc, rsp, _ = await drv.transact(rd)                     # nobody answers
    assert rc == OK and rsp[1] == RSP_ERR_TIMEOUT and not rsp[2], rsp
    await env.sink.recv()
    assert await drv.call("cosim_set_timeout", 0) == OK
    rc, rsp, _ = await drv.transact(far_cmd(rm.CMD_READ_INC, length=4, tid=0x22), max_polls=40)
    assert rc == ERR_TIMEOUT and rsp[2] == 1 and rsp[3] == 0x22, (rc, rsp)
    await env.sink.recv()
    assert not await drv.call("cosim_active")
    # Write stalled mid-packet (link not ready): abort ends it with an EEP.
    env.sink.ready_prob = 0.0
    n = 3 * 4 * DEPTH
    wr = far_cmd(WR | R | I, addr=0x40, length=n, data=bytes(range(256)) * (n // 256 + 1), tid=0x23)
    wr.data = wr.data[:n]
    assert await drv.start(wr) == OK
    assert (await drv.start(wr)) == ERR_BUSY
    for _ in range(5):
        assert (await drv.poll())[0] == 0
    assert await drv.call("cosim_abort") == OK
    env.sink.ready_prob = 1.0
    for _ in range(200):
        rc, rsp = await drv.poll()
        if rc:
            break
    assert rc == 1 and rsp[2] == 1 and rsp[3] == 0x23, (rc, rsp)
    assert (await env.sink.recv())[1] == EEP
    assert await env.csr.rd(Rmap.TX_LEVEL) == 0 and await env.csr.rd(Rmap.RX_LEVEL) == 0
    # The node is usable again.
    serve_recorded(env)
    shadow = Memory()
    await check_cmd(drv, far_cmd(WR | R | I, addr=0x80, length=5, data=bytes(5), tid=0x24), shadow)
    assert (await drv.counters())[:2] == [4, 3]
    assert await env.errors() == 0


@cocotb.test(skip=not PIO)
async def driver_core_reset_and_irq(dut):
    """Soft reset through the driver (configuration kept, refused while a
    command runs); a long read driven from the interrupt line."""
    env, drv = await setup(dut, seed=57)
    await drv.call("cosim_target_config", 0x33, 0x44, 0, 100)
    await drv.call("cosim_set_enables", 1, 1, 0)
    assert await drv.call("cosim_core_reset", 1000) == OK
    assert await env.csr.rd(Rmap.TGT_CFG) == 0x33 | 0x44 << 8
    assert await env.csr.rd(Rmap.CONTROL) == Rmap.INI_ENABLE | Rmap.TGT_ENABLE
    env.sink.ready_prob = 0.0
    rd = far_cmd(rm.CMD_READ_INC, addr=0x0, length=4, tid=0x31)
    assert await drv.start(rd, (ctypes.c_uint8 * 4)()) == OK
    assert await drv.call("cosim_core_reset", 100) == ERR_BUSY
    await drv.call("cosim_abort")
    env.sink.ready_prob = 1.0
    while not (await drv.poll())[0]:
        pass
    # Interrupt-driven: poll only when irq is high (DONE, RX_AVAIL, TX_SPACE).
    n = 5 * 4 * DEPTH + 3
    data = bytes(random.Random(5).randrange(256) for _ in range(n))
    for k, b in enumerate(data):
        env.far_mem.write(0x1000 + k, b)
    await drv.call("cosim_irq_enable", Rmap.IRQ_DONE | Rmap.IRQ_RX_AVAIL | Rmap.IRQ_TX_SPACE)
    buf = (ctypes.c_uint8 * n)()
    assert await drv.start(far_cmd(rm.CMD_READ_INC, addr=0x1000, length=n, tid=0x32), buf) == OK
    polls = 0
    for _ in range(100000):
        if dut.irq.value != 1:
            await RisingEdge(dut.irq)
        polls += 1
        rc, rsp = await drv.poll()
        if rc:
            break
    assert rc == 1 and rsp[4] == n and bytes(buf) == data, (rc, rsp)
    await ClockCycles(env.clk, 3)
    assert dut.irq.value == 0
    dut._log.info("interrupt-driven read of %d bytes: %d polls", n, polls)
    assert await env.errors() == 0


@cocotb.test(skip=PIO)
async def driver_external_mode(dut):
    """External-stream core: no PIO capabilities, PIO data refused
    (ERR_MODE), commands without data still run."""
    env = Env(dut, max_delay=0)
    await env.start()
    drv = CDriver(env)
    rc, caps = await drv.init()
    assert rc == OK and caps[2:5] == [0, 0, 0], caps
    assert await drv.call("cosim_target_config", 0xFE, 0, 0, 100) == OK
    await drv.call("cosim_set_enables", 1, 1, 0)
    env.serve()
    wr = far_cmd(WR | R | I, addr=0x0, length=4, data=bytes(4), tid=0x41)
    assert (await drv.transact(wr))[0] == ERR_MODE
    rd = far_cmd(rm.CMD_READ_INC, addr=0x0, length=4, tid=0x42)
    assert (await drv.transact(rd, rx_cap=4))[0] == ERR_MODE
    rc, rsp, _ = await drv.transact(far_cmd(WR | R | I, addr=0x0, length=0, tid=0x43), tx=b"")
    assert rc == OK and rsp == (0, 0, 0, 0x43, 0), (rc, rsp)
    assert await env.errors() == 0
