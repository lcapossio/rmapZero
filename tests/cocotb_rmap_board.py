# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Board-level regression: the Arty A7 system (rmap_board_sys) as built.

The VexRiscv runs the real firmware (build/fw/fw.mem, $FW_MEM): it brings
both SpaceWire links up and runs its RMAP self-test between the two nodes
while cocotb, on the debug port (the EJTAG-AXI bridge's place on the board),
polls the firmware status, checks the bus (bursts, narrow writes, decode
errors) and finally drives the nodes itself with the C driver (the hardware
test's host path), then has the firmware run its test again.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
from pathlib import Path

import cocotb
from cocotb._bridge import bridge, resume
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotbext.axi import AxiBus, AxiMaster

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fpga" / "arty_a7"))
import board_map as bm  # noqa: E402

from sim_models import heartbeat  # noqa: E402

PARAMS = json.loads(os.environ.get("RMAP_PARAMS", "{}"))
CLOCK_HZ = 100_000_000
UART_DIV = CLOCK_HZ // int(PARAMS.get("UART_BAUD", 115200))

SYS = bm.BASE["SYS"]
RESP_OKAY, RESP_DECERR = 0, 3

U32 = ctypes.c_uint32
RD_FN = ctypes.CFUNCTYPE(U32, U32)
WR_FN = ctypes.CFUNCTYPE(None, U32, U32, U32)


class Board:
    def __init__(self, dut):
        self.dut = dut
        self.uart = bytearray()
        bus = AxiBus.from_prefix(dut, "dbg")
        # The port has no ID/lock/cache/QoS/user signals; cocotbext-axi keeps
        # absent optional signals as None attributes, which it then trips on.
        for ch in (bus.write.aw, bus.write.w, bus.write.b, bus.read.ar, bus.read.r):
            for name in [n for n, v in vars(ch).items() if v is None]:
                delattr(ch, name)
        self.axi = AxiMaster(bus, dut.clk, dut.rst)
        logging.getLogger(f"cocotb.{dut._name}.dbg").setLevel(logging.WARNING)

    async def start(self):
        cocotb.start_soon(Clock(self.dut.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(self.dut, 500.0, "rmap_board"))
        cocotb.start_soon(self._uart_rx())
        self.dut.btn.value = 0
        self.dut.rst.value = 1
        await ClockCycles(self.dut.clk, 20)
        self.dut.rst.value = 0

    async def _uart_rx(self):
        clk, txd = self.dut.clk, self.dut.uart_txd
        while True:
            await FallingEdge(txd)
            await ClockCycles(clk, UART_DIV // 2)
            byte = 0
            for i in range(8):
                await ClockCycles(clk, UART_DIV)
                byte |= int(txd.value) << i
            await ClockCycles(clk, UART_DIV)
            assert int(txd.value) == 1, "UART stop bit"
            self.uart.append(byte)

    def console(self):
        return self.uart.decode("ascii", "replace")

    async def rd(self, addr):
        r = await self.axi.read(addr, 4)
        assert r.resp == RESP_OKAY, f"read 0x{addr:08X}: resp {r.resp}"
        return int.from_bytes(r.data, "little")

    async def wr(self, addr, value, strb=0xF):
        lanes = [i for i in range(4) if strb >> i & 1]
        assert lanes == list(range(lanes[0], lanes[-1] + 1)), f"strobe 0x{strb:X}"
        data = value.to_bytes(4, "little")[lanes[0]:lanes[-1] + 1]
        w = await self.axi.write(addr + lanes[0], data)
        assert w.resp == RESP_OKAY, f"write 0x{addr:08X}: resp {w.resp}"

    async def fw_status(self):
        v = await self.rd(SYS + bm.SYS_REGS["FW_STATUS"])
        return v >> 16, (v >> 8) & 0xFF, v & 0xFF

    async def wait_fw(self, runs, timeout_us=8000):
        """Wait until run `runs` of the firmware self-test has finished."""
        for _ in range(timeout_us // 20):
            await Timer(20, unit="us")
            n, step, state = await self.fw_status()
            if n == runs and state in (bm.FW_STATE_PASS, bm.FW_STATE_FAIL):
                detail = await self.rd(SYS + bm.SYS_REGS["FW_DETAIL"])
                assert state == bm.FW_STATE_PASS, (
                    f"firmware FAIL at step 0x{step:02X}, detail 0x{detail:08X}\n"
                    + self.console())
                return
        raise AssertionError(f"firmware run {runs} did not finish\n" + self.console())

    async def wait_console(self, text, timeout_us=2000):
        """Wait until the UART console contains text. The firmware sets
        FW_STATUS before it prints its verdict, so the last line can still
        be on the wire when wait_fw returns."""
        for _ in range(timeout_us // 20):
            if text in self.console():
                return
            await Timer(20, unit="us")
        raise AssertionError(f"console never showed {text!r}\n" + self.console())


class HostDriver:
    """The C drivers on the debug port (tests/cosim_shim.c, two devices, and
    tests/cosim_dma_shim.c for node A). The DMA driver works on `shadow`, the
    host's copy of memory A, which transact() keeps in step."""

    def __init__(self, board):
        self.board = board
        self.lib = ctypes.CDLL(os.environ["DRIVER_LIB"])
        self.shadow = (U32 * (bm.SIZE["MEM_A"] // 4))()
        self.errors = []

        def rd(addr):
            try:
                return resume(board.rd)(addr)
            except BaseException as e:     # ctypes would swallow it
                self.errors.append(e)
                return 0

        def wr(addr, val, strb):
            try:
                resume(board.wr)(addr, val, strb)
            except BaseException as e:
                self.errors.append(e)

        self._cbs = (RD_FN(rd), WR_FN(wr))
        self.lib.cosim_set_io(*self._cbs)

    async def call(self, name, *args):
        fn = getattr(self.lib, name)
        rc = await bridge(lambda: fn(*args))()
        if self.errors:
            raise self.errors[0]
        return rc

    async def use(self, x):
        await self.call("cosim_select", 0 if x == "A" else 1)

    async def init(self, x):
        await self.use(x)
        caps = (U32 * 6)()
        assert await self.call("cosim_init_at", bm.BASE[f"NODE_{x}"], caps) == 0
        if x == "A":
            self.lib.cosim_dma_set_base(ctypes.c_uint64(
                ctypes.addressof(self.shadow) - bm.BASE["MEM_A"]))
            max_len = U32()
            assert await self.call("cosim_dma_init", bm.BASE["DMA_A"],
                                   ctypes.byref(max_len)) == 0
            assert max_len.value == 4096
        return list(caps)

    async def transact(self, src, dst, code, addr, length, tx=b"", rx_cap=0, key=None, tid=1):
        await self.use(src)
        hdr = (U32 * 10)(code, bm.NODE_LA[dst], bm.NODE_KEY[dst] if key is None else key,
                         bm.NODE_LA[src], tid, 0, addr, length, 0, 0)
        rsp = (U32 * 5)()
        if src == "A":
            return await self._dma_transact(hdr, tx, rx_cap, rsp)
        rx = (ctypes.c_uint8 * max(rx_cap, 1))()
        rc = await self.call("cosim_transact", hdr, None, None, tx or None, len(tx),
                             rx if rx_cap else None, rx_cap, rsp, 0)
        return rc, tuple(rsp), bytes(rx[:rsp[4]])

    async def _dma_transact(self, hdr, tx, rx_cap, rsp):
        base = ctypes.addressof(self.shadow) - bm.BASE["MEM_A"]
        if tx:
            ctypes.memmove(base + bm.DMA_TX, tx, len(tx))
            await self.board.axi.write(bm.DMA_TX, tx)
        rc = await self.call("cosim_dma_start", hdr, None, None,
                             ctypes.c_void_p(base + bm.DMA_TX if tx else None), len(tx),
                             ctypes.c_void_p(base + bm.DMA_RX if rx_cap else None), rx_cap)
        assert rc == 0, rc
        rc = await self.call("cosim_dma_poll", rsp, 0)
        n = self.lib.cosim_dma_rx_count()
        rx = bytes((await self.board.axi.read(bm.DMA_RX, n)).data) if n else b""
        return (0 if rc == 1 else rc), tuple(rsp), rx


WRITE, VERIFY, REPLY, INC = 8, 4, 2, 1
READ_INC = REPLY | INC


async def bus_checks(b):
    """Debug-port accesses through the crossbar's AXI4 -> AXI4-Lite path."""
    assert await b.rd(SYS + bm.SYS_REGS["ID"]) == bm.SYS_ID_VALUE
    assert await b.rd(SYS + bm.SYS_REGS["VERSION"]) == bm.SYS_VERSION_VALUE
    assert await b.rd(SYS + bm.SYS_REGS["CLOCK_HZ"]) == CLOCK_HZ
    # Unmapped addresses answer DECERR.
    r = await b.axi.read(0x5000_0000, 4)
    assert r.resp == RESP_DECERR, r.resp
    w = await b.axi.write(0x4000_8000, b"\x00\x00\x00\x00")
    assert w.resp == RESP_DECERR, w.resp
    # Bursts, including unaligned ends (narrow first and last beats).
    mem = bm.BASE["MEM_B"] + 0x3800
    data = bytes((i * 37 + 11) & 0xFF for i in range(256))
    await b.axi.write(mem, data)
    assert (await b.axi.read(mem, 256)).data == data
    await b.axi.write(mem + 3, b"\xA0\xA1\xA2\xA3\xA4\xA5\xA6\xA7\xA8\xA9\xAA\xAB\xAC")
    got = (await b.axi.read(mem, 20)).data
    assert got == data[:3] + bytes(range(0xA0, 0xAD)) + data[16:20], got.hex()
    # Single-byte and halfword writes keep their strobes.
    await b.wr(mem + 0x100, 0x44332211)
    await b.wr(mem + 0x100, 0x0000BB00, 0x2)
    await b.wr(mem + 0x100, 0xDDCC0000, 0xC)
    assert await b.rd(mem + 0x100) == 0xDDCCBB11


@cocotb.test()
async def firmware_selftest_and_host(dut):
    b = Board(dut)
    await b.start()
    await bus_checks(b)               # while the firmware runs its test
    await b.wait_fw(1)
    await b.wait_console("PASS")
    text = b.console()
    dut._log.info("console:\n%s", text)
    assert "A -> B" in text and "B -> A" in text and "PASS" in text, text
    assert await b.rd(SYS + bm.SYS_REGS["LED"]) == 0x7
    report = [await b.rd(bm.REPORT + 4 * i) for i in range(len(bm.REPORT_WORDS))]
    dut._log.info("throughput report: %s", dict(zip(bm.REPORT_WORDS, report)))
    assert report[0] == bm.DMA_BUF_SIZE
    # 10 bits a character at one bit per clock: 20480 clocks is the link's
    # own time. The DMA must keep it full, but for the write's first fetch.
    for name, clocks in zip(bm.REPORT_WORDS[1:3], report[1:3]):
        assert 20480 < clocks < 20480 * 1.5, (name, clocks)

    # Host path: the C driver on the debug port drives both nodes.
    host = HostDriver(b)
    for x in ("A", "B"):
        caps = await host.init(x)
        assert caps[2] == (x == "B"), caps     # node A: DMA, node B: PIO
    for src, dst, tid in (("B", "A", 0x500), ("A", "B", 0x600)):
        addr = bm.BASE[f"MEM_{dst}"] + 0x3001
        data = bytes((tid + 3 * i) & 0xFF for i in range(41))
        await b.axi.write(addr - 1, bytes(48))      # the RAM is X until written
        rc, rsp, _ = await host.transact(src, dst, WRITE | REPLY | INC, addr, len(data), data,
                                         tid=tid)
        assert rc == 0 and rsp[:3] == (0, 0, 0), (rc, rsp)
        assert (await b.axi.read(addr, len(data))).data == data
        rc, rsp, rx = await host.transact(src, dst, READ_INC, addr, len(data),
                                          rx_cap=64, tid=tid + 1)
        assert rc == 0 and rsp == (0, 0, 0, tid + 1, len(data)) and rx == data, (rc, rsp, rx)
        rc, rsp, _ = await host.transact(src, dst, WRITE | REPLY | INC, addr, 4, b"\0\0\0\0",
                                         key=bm.NODE_KEY[dst] ^ 0xFF, tid=tid + 2)
        assert rc == 0 and rsp[0] == 3, (rc, rsp)          # INVALID_KEY
        assert (await b.axi.read(addr, len(data))).data == data
    # Node B's target uses bursts: 300 unaligned bytes over a 4 KiB boundary.
    addr = bm.BASE["MEM_B"] + 0x2F63
    data = bytes((0x35 + 7 * i) & 0xFF for i in range(300))
    await b.axi.write(addr - 3, bytes(308))
    rc, rsp, _ = await host.transact("A", "B", WRITE | REPLY | INC, addr, 300, data, tid=0x680)
    assert rc == 0 and rsp[:3] == (0, 0, 0), (rc, rsp)
    assert (await b.axi.read(addr - 3, 308)).data == bytes(3) + data + bytes(5)
    rc, rsp, rx = await host.transact("A", "B", READ_INC, addr, 300, rx_cap=300, tid=0x681)
    assert rc == 0 and rsp == (0, 0, 0, 0x681, 300) and rx == data, (rc, rsp, rx)

    # And the firmware runs its test again on request.
    await b.wr(SYS + bm.SYS_REGS["FW_CMD"], bm.FW_CMD_SELFTEST)
    await b.wait_fw(2)
    assert await b.rd(SYS + bm.SYS_REGS["FW_CMD"]) == 0
