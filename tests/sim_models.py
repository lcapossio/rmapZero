# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb bus models shared by the RMAP regressions.

- NCharSource / NCharSink: SpaceWire N-Char AXI-Stream (8-bit tdata, the
  tlast beat is the end marker with tdata/tuser = 0 for EOP, 1 for EEP),
  with random valid/ready throttling and protocol checks.
- AxilMemory: AXI4-Lite slave backed by rmap_model.Memory, with random
  channel delays and per-word SLVERR injection.
- AxilMaster: minimal AXI4-Lite master for configuring CSR blocks.
- AxilCsrMaster: AXI4-Lite master with strobes, AW/W skew and stalled
  responses, for register-block tests.
- Rmap / RmapCsrDriver: rmap_node_axil register map and a driver that runs
  RMAP commands through it.
- InitiatorDriver: drives the raw initiator ports.
- heartbeat: periodic liveness log for long simulations.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import cocotb
from cocotb.queue import Queue
from cocotb.triggers import RisingEdge, Timer
from cocotb.utils import get_sim_time

from rmap_model import EEP, EOP, Memory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
import regmap  # noqa: E402  (sw/regmap.py: the register map)


HANDSHAKE_CYCLES = 200_000      # longest a model waits on a DUT handshake


def _sig(dut, prefix, name):
    return getattr(dut, f"{prefix}_{name}")


async def wait_ready(clk, ready, what, cycles=HANDSHAKE_CYCLES):
    """Wait for the rising edge at which ready is high (the handshake of a
    beat already presented). Fails after cycles edges, so a hung DUT fails
    the test instead of stalling the regression."""
    for _ in range(cycles):
        await RisingEdge(clk)
        if ready.value == 1:
            return
    raise AssertionError(f"{what}: not accepted in {cycles} cycles")


async def heartbeat(dut, period_us: float = 200.0, label: str = "sim"):
    """Log simulated time every period_us so long runs can be watched."""
    while True:
        await Timer(period_us, unit="us")
        dut._log.info("[heartbeat] %s alive at %.1f us", label,
                      get_sim_time("us"))


class NCharSource:
    """Drives an N-Char AXI-Stream: send(body, end) queues one packet."""

    def __init__(self, dut, prefix, clk, idle_prob=0.0, seed=1):
        self.clk = clk
        self.name = prefix
        self.beats = 0                  # beats taken, for wait_idle
        self.tdata = _sig(dut, prefix, "tdata")
        self.tvalid = _sig(dut, prefix, "tvalid")
        self.tready = _sig(dut, prefix, "tready")
        self.tlast = _sig(dut, prefix, "tlast")
        self.tuser = _sig(dut, prefix, "tuser")
        self.idle_prob = idle_prob
        self.rng = random.Random(seed)
        self.queue: Queue = Queue()
        self.idle = True
        self.tvalid.value = 0
        self.tlast.value = 0
        self.tuser.value = 0
        self.tdata.value = 0
        cocotb.start_soon(self._run())

    def send(self, body: bytes, end: str | None = EOP):
        """Queue a packet; end=None sends the body without a marker."""
        self.idle = False
        self.queue.put_nowait((bytes(body), end))

    async def wait_idle(self, cycles=HANDSHAKE_CYCLES):
        """Wait until every queued packet has been sent; fails if no beat
        is taken for cycles edges."""
        seen, still = self.beats, 0
        while not (self.idle and self.queue.empty()):
            await RisingEdge(self.clk)
            if self.beats != seen:
                seen, still = self.beats, 0
            else:
                still += 1
                if still >= cycles:
                    raise AssertionError(f"{self.name}: no beat taken in {cycles} cycles")

    async def _run(self):
        while True:
            body, end = await self.queue.get()
            self.idle = False
            beats = [(b, 0, 0) for b in body]
            if end == EOP:
                beats.append((0, 1, 0))
            elif end == EEP:
                beats.append((1, 1, 1))
            for data, last, user in beats:
                while self.idle_prob and self.rng.random() < self.idle_prob:
                    self.tvalid.value = 0
                    await RisingEdge(self.clk)
                self.tdata.value = data
                self.tlast.value = last
                self.tuser.value = user
                self.tvalid.value = 1
                await wait_ready(self.clk, self.tready, f"{self.name} beat")
                self.beats += 1
            self.tvalid.value = 0
            self.tlast.value = 0
            self.tuser.value = 0
            if self.queue.empty():
                self.idle = True


class NCharSink:
    """Collects N-Char packets as (body, end) with random tready."""

    def __init__(self, dut, prefix, clk, ready_prob=1.0, seed=2):
        self.clk = clk
        self.tdata = _sig(dut, prefix, "tdata")
        self.tvalid = _sig(dut, prefix, "tvalid")
        self.tready = _sig(dut, prefix, "tready")
        self.tlast = _sig(dut, prefix, "tlast")
        self.tuser = _sig(dut, prefix, "tuser")
        self.ready_prob = ready_prob
        self.rng = random.Random(seed)
        self.queue: Queue = Queue()
        self.tready.value = 0
        cocotb.start_soon(self._run())

    async def recv(self, timeout_cycles: int = 20000):
        for _ in range(timeout_cycles):
            if not self.queue.empty():
                return self.queue.get_nowait()
            await RisingEdge(self.clk)
        raise AssertionError("NCharSink: timeout waiting for a packet")

    def empty(self) -> bool:
        return self.queue.empty()

    async def _run(self):
        body = bytearray()
        held = None
        while True:
            ready = 1 if self.rng.random() < self.ready_prob else 0
            self.tready.value = ready
            await RisingEdge(self.clk)
            # Sample right after the edge: values seen by the DUT at it.
            valid = self.tvalid.value == 1
            if valid:
                beat = (int(self.tdata.value), int(self.tlast.value),
                        int(self.tuser.value))
                # AXI-Stream: a stalled beat must hold its payload.
                if held is not None:
                    assert beat == held, f"stalled beat changed {held} -> {beat}"
                if ready:
                    held = None
                    data, last, user = beat
                    if last:
                        assert data in (0, 1) and user == data, \
                            f"bad end marker tdata={data} tuser={user}"
                        self.queue.put_nowait((bytes(body), EEP if data else EOP))
                        body = bytearray()
                    else:
                        body.append(data)
                else:
                    held = beat
            else:
                assert held is None, "TVALID dropped before handshake"


class AxilMemory:
    """AXI4-Lite slave over a byte Memory, with random delays and errors."""

    CHECK = (("aw", ("awaddr",)), ("w", ("wdata", "wstrb")), ("ar", ("araddr",)))

    def __init__(self, dut, prefix, clk, mem: Memory, delay_prob=0.0, seed=3):
        self.clk = clk
        self.dut = dut
        self.p = prefix
        self.mem = mem
        self.delay_prob = delay_prob
        self.rng = random.Random(seed)
        self.writes = 0
        self.reads = 0
        self.log = []           # (awaddr, wdata, wstrb) of every write, in order
        self.err_resp = 2       # BRESP/RRESP of an error word: SLVERR (3: DECERR)
        for name in ("awready", "wready", "bvalid", "arready", "rvalid"):
            _sig(dut, prefix, name).value = 0
        _sig(dut, prefix, "bresp").value = 0
        _sig(dut, prefix, "rresp").value = 0
        _sig(dut, prefix, "rdata").value = 0
        cocotb.start_soon(self._write_loop())
        cocotb.start_soon(self._read_loop())
        for ch, payload in self.CHECK:
            cocotb.start_soon(self._check_hold(ch, payload))

    def s(self, name):
        return _sig(self.dut, self.p, name)

    async def _check_hold(self, ch, payload):
        """AXI: once VALID is high it stays high, with a stable payload,
        until the READY handshake."""
        held = None
        while True:
            await RisingEdge(self.clk)
            valid = self.s(ch + "valid").value == 1
            if not valid:
                assert held is None, \
                    f"AXI-Lite {ch.upper()}VALID dropped before {ch.upper()}READY"
                continue
            beat = tuple(int(self.s(n).value) for n in payload)
            if held is not None:
                assert beat == held, f"AXI-Lite {ch} payload changed while stalled"
            held = beat if self.s(ch + "ready").value != 1 else None

    async def _delay(self):
        while self.delay_prob and self.rng.random() < self.delay_prob:
            await RisingEdge(self.clk)

    async def _write_loop(self):
        while True:
            # Accept AW and W independently, in any order.
            aw = w = None
            while aw is None or w is None:
                self.s("awready").value = int(aw is None and self.rng.random() >= self.delay_prob)
                self.s("wready").value = int(w is None and self.rng.random() >= self.delay_prob)
                await RisingEdge(self.clk)
                if aw is None and self.s("awvalid").value == 1 and self.s("awready").value == 1:
                    aw = int(self.s("awaddr").value)
                if w is None and self.s("wvalid").value == 1 and self.s("wready").value == 1:
                    w = (int(self.s("wdata").value), int(self.s("wstrb").value))
            self.s("awready").value = 0
            self.s("wready").value = 0
            assert aw & 3 == 0, f"unaligned AXI-Lite write address {aw:#x}"
            err = self.mem.word_err(aw, write=True)
            if not err:
                data, strb = w
                for lane in range(4):
                    if strb >> lane & 1:
                        self.mem.write(aw + lane, (data >> (8 * lane)) & 0xFF)
            self.writes += 1
            self.log.append((aw, *w))
            await self._delay()
            self.s("bresp").value = self.err_resp if err else 0
            self.s("bvalid").value = 1
            await wait_ready(self.clk, self.s("bready"), f"AXI-Lite B {aw:#x}")
            self.s("bvalid").value = 0

    async def _read_loop(self):
        while True:
            ar = None
            while ar is None:
                self.s("arready").value = int(self.rng.random() >= self.delay_prob)
                await RisingEdge(self.clk)
                if self.s("arvalid").value == 1 and self.s("arready").value == 1:
                    ar = int(self.s("araddr").value)
            self.s("arready").value = 0
            assert ar & 3 == 0, f"unaligned AXI-Lite read address {ar:#x}"
            err = self.mem.word_err(ar)
            data = 0
            if not err:
                for lane in range(4):
                    data |= self.mem.read(ar + lane) << (8 * lane)
            self.reads += 1
            await self._delay()
            self.s("rdata").value = data
            self.s("rresp").value = self.err_resp if err else 0
            self.s("rvalid").value = 1
            await wait_ready(self.clk, self.s("rready"), f"AXI-Lite R {ar:#x}")
            self.s("rvalid").value = 0


def aligned_bursts(addr, nbytes, burst):
    """(address, beats) of the bursts of an incrementing access: each ends at
    a multiple of `burst` words or at the last word."""
    out = []
    a, end = addr & ~3, (addr + nbytes + 3) & ~3
    while a < end:
        n = min(end, (a // (4 * burst) + 1) * 4 * burst)
        out.append((a, (n - a) // 4))
        a = n
    return out


class AxiMemory(AxilMemory):
    """AxilMemory for the target's AXI4 port (INCR bursts, no IDs). AW and W
    are accepted in any order; `log`, `reads` and `writes` count beats,
    `bursts` lists ("r" / "w", address, beats). latency: clocks before the
    first read beat and before each write response. Checks the burst rules,
    WLAST, that nothing stalled changes and that R and B are never stalled."""

    CHECK = (("aw", ("awaddr", "awlen", "awsize", "awburst")),
             ("w", ("wdata", "wstrb", "wlast")),
             ("ar", ("araddr", "arlen", "arsize", "arburst")))

    def __init__(self, dut, prefix, clk, mem, delay_prob=0.0, seed=3, burst=16, latency=0):
        self.burst, self.latency = burst, latency
        self.bursts = []
        super().__init__(dut, prefix, clk, mem, delay_prob, seed)

    def _addr(self, ch):
        addr, length, size, kind = (int(self.s(ch + n).value)
                                    for n in ("addr", "len", "size", "burst"))
        beats = length + 1
        assert (size, kind, addr & 3) == (2, 1, 0), (ch, hex(addr), size, kind)
        assert beats <= self.burst, f"{ch} burst of {beats} beats"
        assert (addr & 0xFFF) + 4 * beats <= 0x1000, f"{ch} burst crosses 4 KiB: {addr:#x}"
        return addr, beats

    async def _write_loop(self):
        while True:
            aw, beats, last = None, [], False
            while aw is None or not last:
                self.s("awready").value = int(aw is None and self.rng.random() >= self.delay_prob)
                self.s("wready").value = int(not last and self.rng.random() >= self.delay_prob)
                await RisingEdge(self.clk)
                if self.s("awvalid").value == 1 and self.s("awready").value == 1:
                    aw = self._addr("aw")
                if self.s("wvalid").value == 1 and self.s("wready").value == 1:
                    beats.append((int(self.s("wdata").value), int(self.s("wstrb").value)))
                    last = self.s("wlast").value == 1
            self.s("awready").value = 0
            self.s("wready").value = 0
            addr, n = aw
            assert len(beats) == n, f"AWLEN {n} beats at {addr:#x}, WLAST after {len(beats)}"
            self.bursts.append(("w", addr, n))
            bad = False
            for k, (data, strb) in enumerate(beats):
                a = addr + 4 * k
                self.writes += 1
                self.log.append((a, data, strb))
                if self.mem.word_err(a, write=True):
                    bad = True
                    continue
                for lane in range(4):
                    if strb >> lane & 1:
                        self.mem.write(a + lane, (data >> (8 * lane)) & 0xFF)
            for _ in range(self.latency):
                await RisingEdge(self.clk)
            await self._delay()
            self.s("bresp").value = self.err_resp if bad else 0
            self.s("bvalid").value = 1
            await RisingEdge(self.clk)
            assert self.s("bready").value == 1, "BREADY low"
            self.s("bvalid").value = 0

    async def _read_loop(self):
        while True:
            self.s("arready").value = int(self.rng.random() >= self.delay_prob)
            await RisingEdge(self.clk)
            if self.s("arvalid").value != 1 or self.s("arready").value != 1:
                continue
            self.s("arready").value = 0
            addr, n = self._addr("ar")
            self.bursts.append(("r", addr, n))
            for _ in range(self.latency):
                await RisingEdge(self.clk)
            for k in range(n):
                await self._delay()
                a = addr + 4 * k
                self.reads += 1
                err = self.mem.word_err(a)
                self.s("rdata").value = 0xDEADDEAD if err else sum(
                    self.mem.read(a + lane) << (8 * lane) for lane in range(4))
                self.s("rresp").value = self.err_resp if err else 0
                self.s("rvalid").value = 1
                await RisingEdge(self.clk)
                assert self.s("rready").value == 1, "RREADY low"
                self.s("rvalid").value = 0


def target_memory(dut, clk, mem, delay_prob, seed):
    """The memory on the target's m_axi port, by the design's MEM_BURST."""
    burst = int(dut.MEM_BURST.value)
    if burst > 1:
        return AxiMemory(dut, "m_axi", clk, mem, delay_prob, seed, burst=burst)
    return AxilMemory(dut, "m_axi", clk, mem, delay_prob, seed)


def check_bursts_used(dut, axil):
    """With MEM_BURST > 1, writes and reads both reached the longest burst."""
    burst = int(dut.MEM_BURST.value)
    if burst > 1:
        for kind in "wr":
            longest = max((n for k, _, n in axil.bursts if k == kind), default=0)
            assert longest == burst, f"longest {kind} burst {longest}, expected {burst}"


class AxiBurstMemory:
    """AXI4 slave for a DMA master (32-bit data, INCR bursts, no IDs), over a
    bytearray-like object at base. Random stalls; SLVERR for the words in
    err. Checks the burst rules, WLAST and that nothing stalled changes."""

    AR = ("araddr", "arlen", "arsize", "arburst")
    AW = ("awaddr", "awlen", "awsize", "awburst")

    def __init__(self, dut, prefix, clk, mem, base, delay_prob=0.0, latency=0, seed=5):
        self.dut, self.p, self.clk = dut, prefix, clk
        self.mem, self.base = mem, base
        self.delay_prob, self.latency = delay_prob, latency
        self.rng = random.Random(seed)
        self.err = set()                # word addresses answered with SLVERR
        self.bursts = []                # ("r" / "w", address, beats)
        for name in ("arready", "awready", "wready", "rvalid", "rlast", "rdata", "rresp",
                     "bvalid", "bresp"):
            self.s(name).value = 0
        cocotb.start_soon(self._read_loop())
        cocotb.start_soon(self._write_loop())
        for ch, payload in (("ar", self.AR), ("aw", self.AW), ("w", ("wdata", "wstrb", "wlast"))):
            cocotb.start_soon(self._check_hold(ch, payload))

    def s(self, name):
        return _sig(self.dut, self.p, name)

    _check_hold = AxilMemory._check_hold
    _delay = AxilMemory._delay

    async def _addr(self, ch, names):
        """One address handshake: (address, beats)."""
        while True:
            self.s(ch + "ready").value = int(self.rng.random() >= self.delay_prob)
            await RisingEdge(self.clk)
            if self.s(ch + "valid").value == 1 and self.s(ch + "ready").value == 1:
                break
        self.s(ch + "ready").value = 0
        addr, length, size, burst = (int(self.s(n).value) for n in names)
        beats = length + 1
        assert (size, burst, addr & 3) == (2, 1, 0), (ch, hex(addr), size, burst)
        assert (addr & 0xFFF) + 4 * beats <= 0x1000, f"{ch} burst crosses 4 KiB: {addr:#x}"
        off = addr - self.base
        assert 0 <= off and off + 4 * beats <= len(self.mem), f"{ch} outside memory: {addr:#x}"
        return addr, beats

    async def _read_loop(self):
        while True:
            addr, beats = await self._addr("ar", self.AR)
            self.bursts.append(("r", addr, beats))
            for _ in range(self.latency):
                await RisingEdge(self.clk)
            for k in range(beats):
                await self._delay()
                off = addr + 4 * k - self.base
                self.s("rdata").value = int.from_bytes(bytes(self.mem[off:off + 4]), "little")
                self.s("rresp").value = 2 if addr + 4 * k in self.err else 0
                self.s("rlast").value = int(k == beats - 1)
                self.s("rvalid").value = 1
                await wait_ready(self.clk, self.s("rready"), f"AXI R {addr:#x}")
                self.s("rvalid").value = 0

    async def _write_loop(self):
        while True:
            addr, beats = await self._addr("aw", self.AW)
            self.bursts.append(("w", addr, beats))
            bad = False
            for k in range(beats):
                while True:
                    self.s("wready").value = int(self.rng.random() >= self.delay_prob)
                    await RisingEdge(self.clk)
                    if self.s("wvalid").value == 1 and self.s("wready").value == 1:
                        break
                self.s("wready").value = 0
                assert int(self.s("wlast").value) == int(k == beats - 1), "WLAST position"
                data, strb = int(self.s("wdata").value), int(self.s("wstrb").value)
                if addr + 4 * k in self.err:
                    bad = True
                    continue
                for lane in range(4):
                    if strb >> lane & 1:
                        self.mem[addr + 4 * k + lane - self.base] = data >> (8 * lane) & 0xFF
            for _ in range(self.latency):
                await RisingEdge(self.clk)
            await self._delay()
            self.s("bresp").value = 2 if bad else 0
            self.s("bvalid").value = 1
            await wait_ready(self.clk, self.s("bready"), f"AXI B {addr:#x}")
            self.s("bvalid").value = 0


class AxilMaster:
    """Minimal single-outstanding AXI4-Lite master (configuration only)."""

    def __init__(self, dut, prefix, clk, timeout=10000):
        self.dut = dut
        self.p = prefix
        self.clk = clk
        self.timeout = timeout          # cycles per handshake
        for name in ("awvalid", "wvalid", "bready", "arvalid", "rready"):
            _sig(dut, prefix, name).value = 0
        _sig(dut, prefix, "awaddr").value = 0
        _sig(dut, prefix, "wdata").value = 0
        _sig(dut, prefix, "wstrb").value = 0
        _sig(dut, prefix, "araddr").value = 0

    def s(self, name):
        return _sig(self.dut, self.p, name)

    async def _wait(self, name, what):
        for _ in range(self.timeout):
            if self.s(name).value == 1:
                return
            await RisingEdge(self.clk)
        raise AssertionError(what)

    async def write(self, addr: int, data: int):
        self.s("awaddr").value = addr
        self.s("awvalid").value = 1
        self.s("wdata").value = data
        self.s("wstrb").value = 0xF
        self.s("wvalid").value = 1
        self.s("bready").value = 1
        aw_done = w_done = False
        for _ in range(self.timeout):
            if aw_done and w_done:
                break
            await RisingEdge(self.clk)
            if self.s("awready").value == 1:
                aw_done = True
                self.s("awvalid").value = 0
            if self.s("wready").value == 1:
                w_done = True
                self.s("wvalid").value = 0
        else:
            raise AssertionError(f"AXI-Lite write {addr:#x}: AW/W not accepted")
        await self._wait("bvalid", f"AXI-Lite write {addr:#x}: no B response")
        resp = int(self.s("bresp").value)
        await RisingEdge(self.clk)
        self.s("bready").value = 0
        assert resp == 0, f"AXI-Lite write {addr:#x} resp {resp}"

    async def read(self, addr: int) -> int:
        self.s("araddr").value = addr
        self.s("arvalid").value = 1
        self.s("rready").value = 1
        for _ in range(self.timeout):
            await RisingEdge(self.clk)
            if self.s("arready").value == 1:
                break
        else:
            raise AssertionError(f"AXI-Lite read {addr:#x}: AR not accepted")
        self.s("arvalid").value = 0
        await self._wait("rvalid", f"AXI-Lite read {addr:#x}: no R response")
        data = int(self.s("rdata").value)
        resp = int(self.s("rresp").value)
        await RisingEdge(self.clk)
        self.s("rready").value = 0
        assert resp == 0, f"AXI-Lite read {addr:#x} resp {resp}"
        return data


class AxilCsrMaster:
    """AXI4-Lite master for CSR tests: arbitrary write strobes, AW/W skew
    in either order and stalled B/R responses (fixed or random delays).

    While a response is stalled it checks that BVALID/RVALID stay high with
    a stable BRESP/RRESP/RDATA, and every response must be OKAY."""

    def __init__(self, dut, prefix, clk, rng=None, max_delay=0, timeout=20000):
        self.dut = dut
        self.p = prefix
        self.clk = clk
        self.rng = rng or random.Random(7)
        self.max_delay = max_delay      # random per-channel delays 0..max_delay
        self.timeout = timeout
        for name in ("awvalid", "wvalid", "bready", "arvalid", "rready"):
            _sig(dut, prefix, name).value = 0
        for name in ("awaddr", "wdata", "wstrb", "araddr"):
            _sig(dut, prefix, name).value = 0

    def s(self, name):
        return _sig(self.dut, self.p, name)

    def _delay(self, value):
        if value is not None:
            return value
        return self.rng.randint(0, self.max_delay) if self.max_delay else 0

    async def _send(self, valid, ready, delay, what):
        for _ in range(delay):
            await RisingEdge(self.clk)
        self.s(valid).value = 1
        for _ in range(self.timeout):
            await RisingEdge(self.clk)
            if self.s(ready).value == 1:
                self.s(valid).value = 0
                return
        raise AssertionError(what)

    async def _respond(self, valid, ready, delay, payload, what):
        """Wait for a response, stall it delay cycles, then accept it."""
        for _ in range(self.timeout):
            await RisingEdge(self.clk)
            if self.s(valid).value == 1:
                break
        else:
            raise AssertionError(what)
        got = tuple(int(self.s(n).value) for n in payload)
        for _ in range(delay):
            await RisingEdge(self.clk)
            assert self.s(valid).value == 1, f"{what}: VALID dropped while stalled"
            assert tuple(int(self.s(n).value) for n in payload) == got, \
                f"{what}: payload changed while stalled"
        self.s(ready).value = 1
        await RisingEdge(self.clk)
        assert self.s(valid).value == 1
        self.s(ready).value = 0
        return got

    async def write(self, addr, data, strb=0xF, aw_delay=None, w_delay=None, b_delay=None):
        self.s("awaddr").value = addr
        self.s("wdata").value = data & 0xFFFFFFFF
        self.s("wstrb").value = strb
        what = f"AXI-Lite write {addr:#04x}"
        ta = cocotb.start_soon(self._send("awvalid", "awready", self._delay(aw_delay),
                                          what + ": AW not accepted"))
        tw = cocotb.start_soon(self._send("wvalid", "wready", self._delay(w_delay),
                                          what + ": W not accepted"))
        await ta
        await tw
        (resp,) = await self._respond("bvalid", "bready", self._delay(b_delay),
                                      ("bresp",), what + ": no B response")
        assert resp == 0, f"{what}: BRESP {resp}"

    async def read(self, addr, ar_delay=None, r_delay=None):
        self.s("araddr").value = addr
        what = f"AXI-Lite read {addr:#04x}"
        await self._send("arvalid", "arready", self._delay(ar_delay), what + ": AR not accepted")
        data, resp = await self._respond("rvalid", "rready", self._delay(r_delay),
                                         ("rdata", "rresp"), what + ": no R response")
        assert resp == 0, f"{what}: RRESP {resp}"
        return data


class Rmap:
    """rmap_node_axil register map: register offsets (arrays as NAME0) and
    field masks, generated from sw/regmap.py (STATUS.BUSY -> ST_BUSY,
    IRQ_STATUS.DONE -> IRQ_DONE, CSR_ERROR.START -> E_START, CONTROL and
    ACTION bits unprefixed)."""


for _name, _value in regmap.py_constants().items():
    setattr(Rmap, _name, _value)


class RmapCsrDriver:
    """Runs RMAP commands through the rmap_node_axil registers: descriptor,
    PIO write data, START, RX draining while busy, response mailbox.

    transact() has the same result shape as InitiatorDriver.transact()."""

    def __init__(self, master: AxilCsrMaster):
        self.m = master
        self.depth = 0
        self.pio = True
        self.last_abort = 0

    async def rd(self, off):
        return await self.m.read(off)

    async def wr(self, off, value, strb=0xF):
        await self.m.write(off, value, strb)

    async def init(self):
        cap0 = await self.rd(Rmap.CAP0)
        self.pio = bool(cap0 & 1)
        self.depth = (await self.rd(Rmap.CAP1)) & 0xFFFF

    async def setup(self, tla=0xFE, key=0x00, auth_mode=0, timeout=0, auto_tid=False,
                    ini=True, tgt=True):
        await self.wr(Rmap.CONTROL, 0)
        await self.wr(Rmap.TGT_CFG, tla | key << 8 | auth_mode << 16)
        await self.wr(Rmap.TIMEOUT, timeout)
        await self.wr(Rmap.CONTROL, (Rmap.INI_ENABLE if ini else 0) |
                      (Rmap.TGT_ENABLE if tgt else 0) | (Rmap.AUTO_TID if auto_tid else 0))

    async def program(self, c, tid=None):
        """Write the descriptor of rmap_model.Command c (tid overrides c.tid)."""
        path = c.path
        for k in range(0, len(path), 4):
            await self.wr(Rmap.CMD_PATH0 + k, int.from_bytes(path[k:k + 4].ljust(4, b"\0"), "little"))
        ra = c.padded_reply_addr
        for k in range(0, len(ra), 4):
            await self.wr(Rmap.CMD_RA0 + k, int.from_bytes(ra[k:k + 4], "little"))
        await self.wr(Rmap.CMD_ADDR, c.addr)
        await self.wr(Rmap.CMD_LEN, c.length)
        await self.wr(Rmap.CMD_META0, c.tla | c.key << 8 | c.ila << 16 | c.code << 24)
        t = c.tid if tid is None else tid
        await self.wr(Rmap.CMD_META1, t | c.ext << 16 | len(path) << 24 | c.ra_words << 29)

    async def push(self, data: bytes):
        """Write data to TXDATA, four bytes per write (strobed last word)."""
        for k in range(0, len(data), 4):
            chunk = data[k:k + 4]
            await self.wr(Rmap.TXDATA, int.from_bytes(chunk.ljust(4, b"\0"), "little"),
                          (1 << len(chunk)) - 1)

    async def pop(self):
        """One RX entry as (bytes, last), or None if the RX FIFO is empty."""
        head = await self.rd(Rmap.RXHEAD)
        if not head >> 31:
            return None
        word = await self.rd(Rmap.RXDATA)
        n = head & 7
        return word.to_bytes(4, "little")[:n], bool(head & 8)

    async def wait_status(self, mask, value, polls=20000):
        for _ in range(polls):
            st = await self.rd(Rmap.STATUS)
            if st & mask == value:
                return st
        raise AssertionError(f"STATUS {st:#x}: timeout waiting for {mask:#x}={value:#x}")

    async def response(self, ack=True):
        """Read the latched response (status, err, tid, len, abort); ack
        clears DONE."""
        rs = await self.rd(Rmap.RSP_STATUS)
        tid = await self.rd(Rmap.RSP_TID)
        ln = await self.rd(Rmap.RSP_LEN)
        if ack:
            await self.wr(Rmap.IRQ_STATUS, Rmap.IRQ_DONE)
        return rs & 0xFF, (rs >> 8) & 0xF, tid, ln, (rs >> 16) & 1

    async def transact(self, c, polls=200000, start_check=True):
        """Issue c, feed its write data, drain read data while busy, take the
        response. Returns (status, err, tid, data) like InitiatorDriver;
        last_abort keeps the abort flag."""
        from rmap_model import carries_data
        await self.program(c)
        data = c.data[:c.length] if carries_data(c.code) else b""
        cap = 4 * self.depth
        pre = data[:cap]
        await self.push(pre)
        sent = len(pre)
        await self.wr(Rmap.ACTION, Rmap.START)
        if start_check:
            err = await self.rd(Rmap.CSR_ERROR)
            assert not err & Rmap.E_START, f"START rejected, CSR_ERROR {err:#x}"
        rx = bytearray()
        for _ in range(polls):
            if sent < len(data):
                free = self.depth - ((await self.rd(Rmap.TX_LEVEL)) & 0xFFFF)
                chunk = data[sent:sent + 4 * free]
                await self.push(chunk)
                sent += len(chunk)
            got = await self.pop()
            while got is not None:
                rx += got[0]
                got = await self.pop() if not got[1] else None
            st = await self.rd(Rmap.STATUS)
            if st & Rmap.ST_DONE and not st & Rmap.ST_RX_AVAILABLE:
                break
        else:
            raise AssertionError("transact: no response")
        status, err, tid, ln, self.last_abort = await self.response()
        assert self.last_abort or ln == len(rx), (ln, len(rx))
        return status, err, tid, bytes(rx)


class InitiatorDriver:
    """Drives an rmap_initiator user interface (cmd, s_wr, m_rd, rsp).

    pfx is prepended to the port names (e.g. "a_" for a_cmd_valid). The
    abort input (cmd_abort on rmap_initiator, ini_abort on rmap_node) is
    held low; abort() drives it."""

    def __init__(self, dut, clk, pfx="", idle_prob=0.0, ready_prob=1.0, seed=11):
        self.dut = dut
        self.clk = clk
        self.pfx = pfx
        self.idle_prob = idle_prob
        self.ready_prob = ready_prob
        self.rng = random.Random(seed)
        self.rd_queue: Queue = Queue()
        self.wr_queue: Queue = Queue()
        self.s("cmd_valid").value = 0
        self.s("s_wr_tvalid").value = 0
        self.s("s_wr_tdata").value = 0
        self.s("m_rd_tready").value = 0
        self.s("rsp_ready").value = 0
        self.abort_sig = None
        for name in ("cmd_abort", "ini_abort"):
            if hasattr(dut, pfx + name):
                self.abort_sig = self.s(name)
                self.abort_sig.value = 0
        self.last_abort = 0
        self.rd_partial = bytearray()     # m_rd bytes since the last tlast
        cocotb.start_soon(self._wr_driver())
        cocotb.start_soon(self._rd_monitor())

    def s(self, name):
        return getattr(self.dut, self.pfx + name)

    async def _wr_driver(self):
        while True:
            data = await self.wr_queue.get()
            for b in data:
                while self.idle_prob and self.rng.random() < self.idle_prob:
                    self.s("s_wr_tvalid").value = 0
                    await RisingEdge(self.clk)
                self.s("s_wr_tdata").value = b
                self.s("s_wr_tvalid").value = 1
                await wait_ready(self.clk, self.s("s_wr_tready"), "s_wr beat")
            self.s("s_wr_tvalid").value = 0

    async def _rd_monitor(self):
        buf = self.rd_partial
        held = None
        while True:
            ready = int(self.rng.random() < self.ready_prob)
            self.s("m_rd_tready").value = ready
            await RisingEdge(self.clk)
            if self.s("m_rd_tvalid").value == 1:
                beat = (int(self.s("m_rd_tdata").value), int(self.s("m_rd_tlast").value))
                if held is not None:
                    assert beat == held, "m_rd stalled beat changed"
                if ready:
                    held = None
                    buf.append(beat[0])
                    if beat[1]:
                        self.rd_queue.put_nowait(bytes(buf))
                        buf.clear()
                else:
                    held = beat
            else:
                assert held is None, "m_rd TVALID dropped before handshake"

    async def issue(self, c):
        """Present a rmap_model.Command descriptor and queue its data."""
        from rmap_model import carries_data
        path = int.from_bytes(c.path[::-1], "big") if c.path else 0
        ra = c.padded_reply_addr
        self.s("cmd_path").value = path
        self.s("cmd_path_len").value = len(c.path)
        self.s("cmd_tla").value = c.tla
        self.s("cmd_code").value = c.code
        self.s("cmd_key").value = c.key
        self.s("cmd_ra").value = int.from_bytes(ra[::-1], "big") if ra else 0
        self.s("cmd_ra_words").value = c.ra_words
        self.s("cmd_ila").value = c.ila
        self.s("cmd_tid").value = c.tid
        self.s("cmd_ext").value = c.ext
        self.s("cmd_addr").value = c.addr
        self.s("cmd_len").value = c.length
        self.s("cmd_valid").value = 1
        for _ in range(200000):
            await RisingEdge(self.clk)
            if self.s("cmd_ready").value == 1:
                break
        else:
            raise AssertionError("timeout waiting for cmd_ready")
        self.s("cmd_valid").value = 0
        if carries_data(c.code) and c.length:
            self.wr_queue.put_nowait(c.data)

    async def response(self, timeout=200000, allow_abort=False):
        """Wait for the response: (status, err, tid, len). rsp_abort is kept
        in last_abort and must be 0 unless allow_abort."""
        self.s("rsp_ready").value = 1
        for _ in range(timeout):
            await RisingEdge(self.clk)
            if self.s("rsp_valid").value == 1:
                r = (int(self.s("rsp_status").value), int(self.s("rsp_err").value),
                     int(self.s("rsp_tid").value), int(self.s("rsp_len").value))
                self.last_abort = int(self.s("rsp_abort").value)
                self.s("rsp_ready").value = 0
                assert allow_abort or not self.last_abort, f"unexpected rsp_abort, {r}"
                return r
        raise AssertionError("timeout waiting for rsp_valid")

    def take_partial(self) -> bytes:
        """m_rd bytes received without tlast (e.g. after an abort)."""
        data = bytes(self.rd_partial)
        self.rd_partial.clear()
        return data

    async def abort(self, rsp_timeout=200000):
        """Hold the abort input until the response; returns it and checks
        that it is marked aborted."""
        self.abort_sig.value = 1
        try:
            r = await self.response(rsp_timeout, allow_abort=True)
        finally:
            self.abort_sig.value = 0
        return r

    async def rd_data(self, timeout=20000):
        for _ in range(timeout):
            if not self.rd_queue.empty():
                return self.rd_queue.get_nowait()
            await RisingEdge(self.clk)
        raise AssertionError("timeout waiting for m_rd data")

    async def transact(self, c, rsp_timeout=200000):
        """Issue a command, wait for its response and any read data."""
        await self.issue(c)
        st, err, tid, ln = await self.response(rsp_timeout)
        data = await self.rd_data() if ln else b""
        return st, err, tid, data
