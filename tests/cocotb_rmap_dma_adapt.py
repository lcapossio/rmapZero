# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb regression for rtl/rmap_dma_adapt.v: Python plays the initiator on
one side and the DMA on the other, with random lengths, stalls and aborts."""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

INPUTS = ("wr_start", "rsp_done", "rsp_bad", "rd_abandon", "tx_tdata", "tx_tvalid", "tx_tlast",
          "wr_tready", "rd_tdata", "rd_tvalid", "rx_tready")


class Bench:
    def __init__(self, dut, seed, stall):
        self.dut, self.clk = dut, dut.clk
        self.rng = random.Random(seed)
        self.stall = stall
        self.rx_ready = True            # False: the DMA takes nothing
        self.rx_packets, self.rx_part = [], []

    def go(self):
        return self.rng.random() >= self.stall

    async def start(self):
        for name in INPUTS:
            getattr(self.dut, name).value = 0
        self.dut.rst.value = 1
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        await ClockCycles(self.clk, 3)
        self.dut.rst.value = 0
        await RisingEdge(self.clk)
        cocotb.start_soon(self._rx())

    async def pulse(self, name):
        getattr(self.dut, name).value = 1
        await RisingEdge(self.clk)
        getattr(self.dut, name).value = 0

    async def respond(self, bad):
        self.dut.rsp_bad.value = int(bad)
        await self.pulse("rsp_done")
        self.dut.rsp_bad.value = 0

    async def dma_tx(self, data):
        """The DMA's packet; a beat on offer does not change."""
        d = self.dut
        for k, b in enumerate(data):
            while not self.go():
                await RisingEdge(self.clk)
            d.tx_tdata.value, d.tx_tlast.value, d.tx_tvalid.value = b, int(k == len(data) - 1), 1
            while True:
                await RisingEdge(self.clk)
                if d.tx_tready.value == 1:
                    break
            d.tx_tvalid.value = 0

    async def take(self, n):
        """The initiator takes n write bytes."""
        d, got = self.dut, []
        while len(got) < n:
            d.wr_tready.value = int(self.go())
            await RisingEdge(self.clk)
            if d.wr_tvalid.value == 1 and d.wr_tready.value == 1:
                got.append(int(d.wr_tdata.value))
        d.wr_tready.value = 0
        return bytes(got)

    async def deliver(self, data):
        d = self.dut
        for b in data:
            while not self.go():
                await RisingEdge(self.clk)
            d.rd_tdata.value, d.rd_tvalid.value = b, 1
            while True:
                await RisingEdge(self.clk)
                if d.rd_tready.value == 1:
                    break
            d.rd_tvalid.value = 0

    async def _rx(self):
        d, held = self.dut, None
        while True:
            ready = int(self.rx_ready and self.go())
            d.rx_tready.value = ready
            in_rst = d.rst.value == 1       # rst withdraws a beat on offer
            await RisingEdge(self.clk)
            if d.rx_tvalid.value != 1:
                assert held is None or in_rst, "rx_tvalid dropped before the handshake"
                held = None
                continue
            beat = tuple(int(getattr(d, f"rx_{n}").value) for n in ("tdata", "tlast", "tuser"))
            assert held in (None, beat), "stalled rx beat changed"
            held = None if ready else beat
            if ready:
                self.rx_part.append(beat[0])
                assert beat[1] or not beat[2], "tuser before tlast"
                if beat[1]:
                    self.rx_packets.append((bytes(self.rx_part), beat[2]))
                    self.rx_part = []

    async def idle(self, cycles=20000):
        for _ in range(cycles):
            await RisingEdge(self.clk)
            if self.dut.idle.value == 1:
                return
        raise AssertionError("adapter not idle")


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.5])
async def random_commands(dut, stall):
    """Every command gets its own packets: whole or short writes, replies
    with a good or bad end, aborted replies."""
    b = Bench(dut, 7, stall)
    await b.start()
    rng = b.rng
    seen = set()
    for n in range(400):
        length = rng.choice([1, 1, 2, 3, 17])
        write, read = rng.choice([(1, 0), (0, 1), (1, 1), (0, 0)])
        tx = bytes(rng.randrange(256) for _ in range(length))
        feeder = None
        if rng.random() < 0.5 and write:        # the DMA may be there first
            feeder = cocotb.start_soon(b.dma_tx(tx))
            await ClockCycles(b.clk, rng.randrange(4))
            assert dut.wr_tvalid.value == 0, "write data offered outside a command"
        if write:
            await b.pulse("wr_start")
            feeder = feeder or cocotb.start_soon(b.dma_tx(tx))
            took = rng.choice([length, rng.randrange(length + 1)])
            assert await b.take(took) == tx[:took]
        rx = bytes(rng.randrange(1, 256) for _ in range(rng.choice([0, 1, 2, 9]))) if read else b""
        abort = rng.random() < 0.3
        bad = abort or rng.random() < 0.3
        await b.deliver(rx)
        extra = b""
        if abort and rx:                        # bytes on offer when the abort comes
            extra = bytes([0xEE]) * rng.randrange(3)
            more = cocotb.start_soon(b.deliver(extra))
            await ClockCycles(b.clk, rng.randrange(4))
            dut.rd_abandon.value = 1
            await more
        for _ in range(rng.randrange(3)):
            await RisingEdge(b.clk)
        await b.respond(bad)
        dut.rd_abandon.value = 0
        await b.idle()
        if feeder is not None:
            await feeder
        assert not b.rx_part
        if not rx:
            assert not b.rx_packets, n
            continue
        (data, user), = b.rx_packets
        b.rx_packets.clear()
        assert user == int(bad), n
        pad = abort and data[-1:] == b"\0"
        got = data[:-1] if pad else data
        assert got.startswith(rx) and extra.startswith(got[len(rx):]), (n, data, rx)
        seen.add((abort, pad))
    assert (False, False) in seen and (True, False) in seen
    if stall:
        assert (True, True) in seen, "the pad byte was not exercised"


@cocotb.test()
async def dma_taking_nothing(dut):
    """An abort completes with the DMA stalled; the packet waits for it. rst
    forgets an owned write packet and a held reply."""
    b = Bench(dut, 9, 0.0)
    await b.start()
    b.rx_ready = False
    await b.deliver(b"\x11")
    feeder = cocotb.start_soon(b.deliver(b"\x22\x33"))
    await ClockCycles(b.clk, 10)
    assert dut.rd_tready.value == 0 and dut.rx_tvalid.value == 1
    dut.rd_abandon.value = 1
    await feeder
    await b.respond(True)
    dut.rd_abandon.value = 0
    await ClockCycles(b.clk, 10)
    assert dut.idle.value == 0
    b.rx_ready = True
    await b.idle()
    assert b.rx_packets == [(b"\x11\x00", 1)]

    b.rx_packets.clear()
    b.rx_ready = False
    await b.pulse("wr_start")
    await b.deliver(b"\x44")
    await b.respond(True)
    await ClockCycles(b.clk, 5)
    assert dut.idle.value == 0
    await b.pulse("rst")
    await RisingEdge(b.clk)
    assert dut.idle.value == 1 and dut.tx_tready.value == 0
    b.rx_ready = True
    await b.deliver(b"\x55\x66")
    await b.respond(False)
    await b.idle()
    assert b.rx_packets == [(b"\x55\x66", 0)]
