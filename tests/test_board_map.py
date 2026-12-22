# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""fpga/arty_a7/board_map.py against what it describes: the crossbar YAML,
the system register RTL and the generated firmware header."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "fpga" / "arty_a7"
sys.path.insert(0, str(BOARD))

import board  # noqa: E402
import board_map as bm  # noqa: E402


def test_slaves_match_crossbar_yaml():
    text = (BOARD / "rmap_board_xbar.yaml").read_text()
    slaves = {}
    for design in text.split("  - name: ")[1:]:
        slaves[design.split()[0]] = [
            (int(b.replace("_", ""), 16), int(s, 16)) for b, s in
            re.findall(r"base:\s*(0x[0-9A-Fa-f_]+).*?\n\s*size:\s*(0x[0-9A-Fa-f]+)",
                       design.split("slaves:", 1)[1])]
    assert list(slaves) == [v.stem for v in board.XBAR_V]
    main, regs = slaves["rmap_board_xbar"], slaves["rmap_board_regbus"]
    lo, size = bm.REG_WINDOW
    assert main[0] == bm.REG_WINDOW
    assert all(lo <= b and b + s <= lo + size for b, s in regs)
    assert regs + main[1:] == [(base, size) for _, base, size in bm.SLAVES]
    for base, size in regs + main:
        assert size & (size - 1) == 0 and base % size == 0


def test_system_registers_match_rtl():
    rtl = (BOARD / "rtl" / "rmap_board_regs.v").read_text()
    offs = {name: int(off, 16) for name, off in
            re.findall(r"localparam \[5:0\] R_(\w+)\s*= 6'h([0-9A-F]+) >> 2;", rtl)}
    assert offs == bm.SYS_REGS
    assert f"32'h{bm.SYS_ID_VALUE:08X}" in rtl
    sys_v = (BOARD / "rtl" / "rmap_board_sys.v").read_text()
    for name, base, size in bm.SLAVES:
        assert f"0x{base >> 16:04X}_{base & 0xFFFF:04X}" in sys_v, name


def test_version_default_matches():
    rtl = (BOARD / "rtl" / "rmap_board_regs.v").read_text()
    m = re.search(r"parameter \[31:0\]\s+VERSION\s*=\s*32'h([0-9A-Fa-f]+)", rtl)
    assert m and int(m.group(1), 16) == bm.SYS_VERSION_VALUE


def test_firmware_header_current():
    assert (ROOT / bm.HEADER_PATH).read_bytes().decode("utf-8") == bm.render_header()


def test_crossbar_matches_yaml():
    assert set(board.xbar_digests_in_rtl()) == {board.yaml_digest()}
