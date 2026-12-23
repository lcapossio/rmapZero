# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Hardware test of the Arty A7 board system over JTAG.

Needs a programmed Arty A7-100T (`python build.py board-program`) and Vivado's
hw_server on localhost:3121; run with `python build.py board-test`, which sets
RMAP_HW=1 (the tests skip without it). The host reaches the system bus
through the fcapz EJTAG-AXI bridge (USER4), using the fcapz host package from
the third_party/fcapz submodule, so host and bridge RTL are the same release.

The tests check the system registers and the bus, have the VexRiscv run its
RMAP self-test, read its throughput figures, and drive both nodes from the
host with the C drivers (sw/rmap_dma.c for node A, sw/rmap_node.c for node B,
through the tests/cosim_*shim.c entry points, register accesses over JTAG).
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

import pytest

BOARD = Path(__file__).resolve().parent
ROOT = BOARD.parents[1]
sys.path.insert(0, str(BOARD))
sys.path.insert(0, str(ROOT / "third_party" / "fcapz" / "host"))

import board  # noqa: E402
import board_map as bm  # noqa: E402

pytestmark = pytest.mark.skipif(os.environ.get("RMAP_HW") != "1",
                                reason="hardware test: run `python build.py board-test`")

SYS = bm.BASE["SYS"]
BURST = 16
WRITE, VERIFY, REPLY, INC = 8, 4, 2, 1
READ_INC = REPLY | INC
STATUS_INVALID_KEY = 3

U32 = ctypes.c_uint32
RD_FN = ctypes.CFUNCTYPE(U32, U32)
WR_FN = ctypes.CFUNCTYPE(None, U32, U32, U32)


@pytest.fixture(scope="module")
def bus():
    from fcapz.ejtagaxi import EjtagAxiController
    from fcapz.transport import XilinxHwServerTransport
    port = int(os.environ.get("RMAP_HW_PORT", "3121"))
    transport = XilinxHwServerTransport(port=port, fpga_name=board.FPGA_NAME)
    ctl = EjtagAxiController(transport, chain=4)
    ctl.connect()
    yield ctl
    ctl.close()


def sysreg(ctl, name):
    return ctl.axi_read(SYS + bm.SYS_REGS[name])


def wait_fw(ctl, runs, timeout_s=10.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        v = sysreg(ctl, "FW_STATUS")
        n, step, state = v >> 16, (v >> 8) & 0xFF, v & 0xFF
        if n == runs and state in (bm.FW_STATE_PASS, bm.FW_STATE_FAIL):
            assert state == bm.FW_STATE_PASS, (
                f"firmware FAIL at step 0x{step:02X}, detail 0x{sysreg(ctl, 'FW_DETAIL'):08X}")
            return
        time.sleep(0.05)
    raise AssertionError(f"firmware run {runs} did not finish (FW_STATUS 0x{v:08X})")


def test_identity(bus):
    assert sysreg(bus, "ID") == bm.SYS_ID_VALUE
    assert sysreg(bus, "VERSION") == bm.SYS_VERSION_VALUE
    assert sysreg(bus, "CLOCK_HZ") == 100_000_000
    for x in ("A", "B"):
        assert bus.axi_read(bm.BASE[f"SPW_{x}"] + bm.SPW_REGS["CORE_ID"]) == bm.SPW_CORE_ID_VALUE
        assert bus.axi_read(bm.BASE[f"NODE_{x}"]) == 0x524D4150      # rmap_node_axil "RMAP"


def test_decode_error(bus):
    from fcapz.ejtagaxi import AXIError
    with pytest.raises(AXIError):
        bus.axi_read(0x5000_0000)


def test_scratch_and_memory(bus):
    bus.axi_write(SYS + bm.SYS_REGS["SCRATCH"], 0xA5A55A5A)
    assert sysreg(bus, "SCRATCH") == 0xA5A55A5A
    bus.axi_write(SYS + bm.SYS_REGS["SCRATCH"], 0x0000C300, 0x2)
    assert sysreg(bus, "SCRATCH") == 0xA5A5C35A
    base = bm.BASE["MEM_B"] + 0x3C00
    words = [(i * 0x01010101 + 0x10203040) & 0xFFFFFFFF for i in range(64)]
    bus.write_block(base, words)
    assert bus.read_block(base, 64) == words
    # Bursts of BURST beats, the bridge's FIFO_DEPTH in arty_a7_rmap_top.v.
    rev = words[::-1]
    for i in range(0, len(rev), BURST):
        bus.burst_write(base + 4 * i, rev[i:i + BURST])
    assert [w for i in range(0, len(rev), BURST)
            for w in bus.burst_read(base + 4 * i, BURST)] == rev


def test_firmware_selftest(bus):
    runs = sysreg(bus, "FW_STATUS") >> 16
    bus.axi_write(SYS + bm.SYS_REGS["FW_CMD"], bm.FW_CMD_SELFTEST)
    wait_fw(bus, runs + 1)
    assert sysreg(bus, "LED") == 0x7


def test_throughput(bus):
    """What the firmware measured in its last run (100 Mbit/s link)."""
    wait_fw(bus, sysreg(bus, "FW_STATUS") >> 16)
    report = dict(zip(bm.REPORT_WORDS, bus.read_block(bm.REPORT, len(bm.REPORT_WORDS))))
    n = report.pop("BYTES")
    assert n == bm.DMA_BUF_SIZE
    for name, clocks in report.items():
        print(f"{name}: {n} bytes in {clocks} clocks, {n * 100 / clocks:.2f} MB/s at 100 MHz")
    # The link's own time is 10 clocks a byte.
    for name in ("DMA_WRITE", "DMA_READ"):
        assert 10 * n < report[name] < 15 * n, (name, report[name])


class HostDriver:
    """The C drivers on the host; their register accesses go over JTAG. The
    DMA driver works on `shadow`, the host's copy of memory A, which
    transact() keeps in step."""

    def __init__(self, ctl):
        self.ctl = ctl
        self.lib = ctypes.CDLL(str(board.build_host_driver()))
        self.shadow = (U32 * (bm.SIZE["MEM_A"] // 4))()
        self.errors = []

        def rd(addr):
            try:
                return ctl.axi_read(addr)
            except BaseException as e:     # ctypes would swallow it
                self.errors.append(e)
                return 0

        def wr(addr, val, strb):
            try:
                ctl.axi_write(addr, val, strb)
            except BaseException as e:
                self.errors.append(e)

        self._cbs = (RD_FN(rd), WR_FN(wr))
        self.lib.cosim_set_io(*self._cbs)

    def call(self, name, *args):
        rc = getattr(self.lib, name)(*args)
        if self.errors:
            raise self.errors[0]
        return rc

    def init(self, x):
        self.call("cosim_select", 0 if x == "A" else 1)
        caps = (U32 * 6)()
        assert self.call("cosim_init_at", bm.BASE[f"NODE_{x}"], caps) == 0
        if x == "A":
            self.lib.cosim_dma_set_base(ctypes.c_uint64(
                ctypes.addressof(self.shadow) - bm.BASE["MEM_A"]))
            max_len = U32()
            assert self.call("cosim_dma_init", bm.BASE["DMA_A"], ctypes.byref(max_len)) == 0
        return list(caps)

    def transact(self, src, dst, code, addr, length, tx=b"", rx_cap=0, key=None, tid=1):
        self.call("cosim_select", 0 if src == "A" else 1)
        hdr = (U32 * 10)(code, bm.NODE_LA[dst], bm.NODE_KEY[dst] if key is None else key,
                         bm.NODE_LA[src], tid, 0, addr, length, 0, 0)
        rsp = (U32 * 5)()
        if src == "A":
            return self._dma_transact(hdr, tx, rx_cap, rsp)
        rx = (ctypes.c_uint8 * max(rx_cap, 1))()
        rc = self.call("cosim_transact", hdr, None, None, tx or None, len(tx),
                       rx if rx_cap else None, rx_cap, rsp, 0)
        return rc, tuple(rsp), bytes(rx[:rsp[4]])

    def _dma_transact(self, hdr, tx, rx_cap, rsp):
        base = ctypes.addressof(self.shadow) - bm.BASE["MEM_A"]
        if tx:
            ctypes.memmove(base + bm.DMA_TX, tx, len(tx))
            padded = tx + bytes(-len(tx) % 4)
            self.ctl.write_block(bm.DMA_TX, [int.from_bytes(padded[i:i + 4], "little")
                                             for i in range(0, len(padded), 4)])
        rc = self.call("cosim_dma_start", hdr, None, None,
                       ctypes.c_void_p(base + bm.DMA_TX if tx else None), len(tx),
                       ctypes.c_void_p(base + bm.DMA_RX if rx_cap else None), rx_cap)
        assert rc == 0, rc
        rc = self.call("cosim_dma_poll", rsp, 0)
        n = self.lib.cosim_dma_rx_count()
        words = self.ctl.read_block(bm.DMA_RX, (n + 3) // 4) if n else []
        return ((0 if rc == 1 else rc), tuple(rsp),
                b"".join(w.to_bytes(4, "little") for w in words)[:n])


def test_host_driver(bus):
    # The firmware has finished its run (it leaves the nodes configured and
    # the links up) and only watches FW_CMD now.
    wait_fw(bus, sysreg(bus, "FW_STATUS") >> 16)
    host = HostDriver(bus)
    for x in ("A", "B"):
        assert host.init(x)[2] == (x == "B")     # node A: DMA, node B: PIO
    for src, dst, tid in (("B", "A", 0x700), ("A", "B", 0x800)):
        addr = bm.BASE[f"MEM_{dst}"] + 0x3001
        data = bytes((tid + 5 * i) & 0xFF for i in range(41))
        rc, rsp, _ = host.transact(src, dst, WRITE | REPLY | INC, addr, len(data), data, tid=tid)
        assert rc == 0 and rsp[:3] == (0, 0, 0), (rc, rsp)
        words = bus.read_block(addr - 1, 12)
        got = b"".join(w.to_bytes(4, "little") for w in words)[1:1 + len(data)]
        assert got == data, got.hex()
        rc, rsp, rx = host.transact(src, dst, READ_INC, addr, len(data), rx_cap=64, tid=tid + 1)
        assert rc == 0 and rsp == (0, 0, 0, tid + 1, len(data)) and rx == data, (rc, rsp, rx)
        rc, rsp, _ = host.transact(src, dst, WRITE | VERIFY | REPLY | INC, addr, 8, bytes(8),
                                   key=bm.NODE_KEY[dst] ^ 0xFF, tid=tid + 2)
        assert rc == 0 and rsp[0] == STATUS_INVALID_KEY, (rc, rsp)
        rc, rsp, rx = host.transact(src, dst, READ_INC, addr, len(data), rx_cap=64, tid=tid + 3)
        assert rc == 0 and rx == data, (rc, rsp, rx)
    # Node B's target uses bursts: 300 unaligned bytes over a 4 KiB boundary.
    addr = bm.BASE["MEM_B"] + 0x2F63
    data = bytes((0x35 + 7 * i) & 0xFF for i in range(300))
    bus.write_block(addr - 3, [0] * 77)
    rc, rsp, _ = host.transact("A", "B", WRITE | REPLY | INC, addr, 300, data, tid=0x900)
    assert rc == 0 and rsp[:3] == (0, 0, 0), (rc, rsp)
    got = b"".join(w.to_bytes(4, "little") for w in bus.read_block(addr - 3, 77))
    assert got == bytes(3) + data + bytes(5), got.hex()
    rc, rsp, rx = host.transact("A", "B", READ_INC, addr, 300, rx_cap=300, tid=0x901)
    assert rc == 0 and rsp == (0, 0, 0, 0x901, 300) and rx == data, (rc, rsp, rx)
