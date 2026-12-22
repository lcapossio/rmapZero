# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb regression for rtl/rmap_node_axil.v with PIO_ENABLE=0.

Commands and responses go through the registers; write data comes in on
s_wr and read data leaves on m_rd (as from / to a data mover), both with
random throttling.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.queue import Queue
from cocotb.triggers import ClockCycles, RisingEdge

import rmap_model as rm
from rmap_model import EEP, Memory
from cocotb_rmap_node_axil import Env, far_cmd, strip_path
from rmap_model import TargetConfig, TargetModel, carries_data
from sim_models import Rmap, wait_ready

WR, V, R, I = rm.CMD_WRITE, rm.FLAG_VERIFY, rm.FLAG_REPLY, rm.FLAG_INC


class Streams:
    """s_wr source and m_rd sink of the external data path."""

    def __init__(self, dut, clk, idle_prob=0.0, ready_prob=1.0, seed=31):
        self.dut = dut
        self.clk = clk
        self.idle_prob = idle_prob
        self.ready_prob = ready_prob
        self.rng = random.Random(seed)
        self.wr_queue: Queue = Queue()
        self.rd_packets: list[bytes] = []
        self.rd_partial = bytearray()
        cocotb.start_soon(self._wr())
        cocotb.start_soon(self._rd())

    async def _wr(self):
        while True:
            data = await self.wr_queue.get()
            for b in data:
                while self.idle_prob and self.rng.random() < self.idle_prob:
                    self.dut.s_wr_tvalid.value = 0
                    await RisingEdge(self.clk)
                self.dut.s_wr_tdata.value = b
                self.dut.s_wr_tvalid.value = 1
                await wait_ready(self.clk, self.dut.s_wr_tready, "s_wr beat")
            self.dut.s_wr_tvalid.value = 0

    async def _rd(self):
        held = None
        while True:
            ready = int(self.rng.random() < self.ready_prob)
            self.dut.m_rd_tready.value = ready
            await RisingEdge(self.clk)
            if self.dut.m_rd_tvalid.value == 1:
                beat = (int(self.dut.m_rd_tdata.value), int(self.dut.m_rd_tlast.value))
                if held is not None:
                    assert beat == held, "m_rd stalled beat changed"
                if ready:
                    held = None
                    self.rd_partial.append(beat[0])
                    if beat[1]:
                        self.rd_packets.append(bytes(self.rd_partial))
                        self.rd_partial.clear()
                else:
                    held = beat
            else:
                assert held is None, "m_rd TVALID dropped before handshake"


async def transact_ext(env, st, c):
    """Run c with its data on the external streams."""
    csr = env.csr
    await csr.program(c)
    await csr.wr(Rmap.ACTION, Rmap.START)
    assert not await env.errors()
    if carries_data(c.code) and c.length:
        st.wr_queue.put_nowait(c.data)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    status, err, tid, ln, abort = await csr.response()
    assert not abort
    data = b""
    if ln:
        assert st.rd_packets, "no m_rd packet"
        data = st.rd_packets.pop(0)
        assert len(data) == ln
    assert not st.rd_packets and not st.rd_partial
    return status, err, tid, data


@cocotb.test()
async def external_mode_registers(dut):
    """Capabilities report the external data path; the PIO windows are
    inert."""
    env = Env(dut)
    await env.start()
    csr = env.csr
    assert await csr.rd(Rmap.CAP0) & 0xF == 0b0110        # external, abort
    assert await csr.rd(Rmap.CAP1) == 0
    await csr.wr(Rmap.TXDATA, 0x11223344)
    assert await csr.rd(Rmap.TX_LEVEL) == 0
    assert await csr.rd(Rmap.RXDATA) == 0
    assert await csr.rd(Rmap.RXHEAD) == 0
    assert await csr.rd(Rmap.RX_LEVEL) == 0
    assert await env.errors() == 0
    assert dut.s_wr_tready.value == 0 and dut.m_rd_tvalid.value == 0


@cocotb.test()
async def external_streams_commands(dut):
    """Random commands with data on s_wr / m_rd under back-pressure."""
    env = Env(dut, seed=33, stall=0.2, max_delay=1)
    await env.start()
    st = Streams(dut, env.clk, idle_prob=0.3, ready_prob=0.6)
    await env.csr.setup(timeout=0)
    env.serve()
    shadow = Memory()
    rng = random.Random(33)
    for n in range(60):
        code = rng.choice([WR | R | I, WR | I, rm.CMD_READ_INC, rm.CMD_RMW_INC, WR | V | R | I])
        length = rng.choice([0, 2, 4, 8]) if code == rm.CMD_RMW_INC else \
            rng.choice([1, 4, 8]) if code & V else rng.choice([0, 1, 7, 64, 300])
        c = far_cmd(code, addr=0x100 + rng.randrange(32), length=length,
                    data=bytes(rng.randrange(256) for _ in range(length)), tid=n)
        exp = TargetModel(TargetConfig(tla=c.tla, key=c.key), shadow).execute(c.build())
        status, err, tid, data = await transact_ext(env, st, c)
        assert (status, err, tid) == (exp.status, 0, n), (n, status, err, tid)
        if exp.reply is not None and not (code & WR):
            assert data == rm.parse_reply(strip_path(exp.reply)).data, n
    assert env.far_mem.data == shadow.data


@cocotb.test()
async def external_abort(dut):
    """ABORT with s_wr starved, and with m_rd stalled mid-reply (completes
    once the held m_rd beat has been taken)."""
    env = Env(dut, seed=35)
    await env.start()
    st = Streams(dut, env.clk)
    csr = env.csr
    await csr.setup(timeout=0)
    wr = far_cmd(WR | R | I, addr=0x40, length=8, data=bytes(range(8)), tid=1)
    await csr.program(wr)
    await csr.wr(Rmap.ACTION, Rmap.START)
    st.wr_queue.put_nowait(wr.data[:3])
    await ClockCycles(env.clk, 50)
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.response() == (0, 0, 1, 0, 1)
    assert await env.sink.recv() == (wr.build()[:len(wr.header()) + 3], EEP)

    env.serve()
    st.ready_prob = 0.0
    rd = far_cmd(rm.CMD_READ_INC, addr=0x40, length=40, tid=2)
    await csr.program(rd)
    await csr.wr(Rmap.ACTION, Rmap.START)
    await ClockCycles(env.clk, 300)
    assert dut.m_rd_tvalid.value == 1
    await csr.wr(Rmap.ACTION, Rmap.ABORT)
    await ClockCycles(env.clk, 100)
    assert await csr.rd(Rmap.STATUS) & Rmap.ST_RECOVERING
    st.ready_prob = 1.0
    await csr.wait_status(Rmap.ST_DONE, Rmap.ST_DONE)
    assert await csr.response() == (0, 0, 2, 0, 1)
    assert len(st.rd_partial) == 1 and not st.rd_packets
    st.rd_partial.clear()
    shadow = Memory()
    c = far_cmd(rm.CMD_READ_INC, addr=0x40, length=12, tid=3)
    exp = TargetModel(TargetConfig(tla=c.tla, key=c.key), shadow).execute(c.build())
    assert await transact_ext(env, st, c) == (0, 0, 3, rm.parse_reply(strip_path(exp.reply)).data)
