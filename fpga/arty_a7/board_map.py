# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Arty A7 board system address map, system registers and firmware protocol.

Single description for the firmware header (fpga/arty_a7/fw/board_map.h,
written by `python build.py fw`), the board simulation and the hardware test.
The bus decode itself lives in rmap_board_xbar.yaml; tests/test_board_map.py
checks that the two agree.
"""

from __future__ import annotations

HEADER_PATH = "fpga/arty_a7/fw/board_map.h"

# Register window: the slaves inside it sit behind rmap_board_regbus, the
# others on rmap_board_xbar itself.
REG_WINDOW = (0x4000_0000, 0x40000)

# Bus slaves: (name, base, size), by address.
SLAVES = [
    ("SYS", 0x4000_0000, 0x1000),
    ("NODE_A", 0x4001_0000, 0x1000),
    ("SPW_A", 0x4001_1000, 0x1000),
    ("NODE_B", 0x4002_0000, 0x1000),
    ("SPW_B", 0x4002_1000, 0x1000),
    ("DMA_A", 0x4003_0000, 0x10000),
    ("MEM_A", 0x4004_0000, 0x4000),
    ("MEM_B", 0x4005_0000, 0x4000),
]
BASE = {name: base for name, base, _ in SLAVES}
SIZE = {name: size for name, _, size in SLAVES}

# System registers (rtl/rmap_board_regs.v).
SYS_ID_VALUE = 0x524D4253       # "RMBS"
SYS_VERSION_VALUE = 0x00010100  # 1.1.0
SYS_REGS = {
    "ID": 0x00,
    "VERSION": 0x04,
    "SCRATCH": 0x08,
    "LED": 0x0C,
    "FW_CMD": 0x10,
    "FW_STATUS": 0x14,
    "FW_DETAIL": 0x18,
    "UART": 0x1C,
    "CLOCK_HZ": 0x20,
    "INPUTS": 0x24,
}

# spw_axi_top CSR (spacewire_reloaded README).
SPW_REGS = {"CORE_ID": 0x00, "CONTROL": 0x08, "STATUS": 0x0C, "TXDIVCNT": 0x10}
SPW_CORE_ID_VALUE = 0x53505752  # "SPWR"
SPW_CTRL_AUTOSTART = 1 << 1
SPW_CTRL_LINKSTART = 1 << 2
SPW_STATUS_RUNNING = 1 << 2

# Firmware protocol. The host writes FW_CMD; the firmware clears it when it
# takes the command. FW_STATUS = {runs[31:16], step[15:8], state[7:0]}; on a
# failure FW_DETAIL holds the failing value (a driver error code or a word).
FW_CMD_SELFTEST = 0x1
FW_STATE_IDLE = 0x0
FW_STATE_RUNNING = 0x1
FW_STATE_PASS = 0x2
FW_STATE_FAIL = 0x3

# RMAP identities the firmware gives the two nodes.
NODE_LA = {"A": 0x10, "B": 0x20}
NODE_KEY = {"A": 0x0A, "B": 0x0B}
# Run-state TX divider: 100 MHz / (9 + 1) = 10 Mbit/s.
SPW_TXDIV = 9
# Divider for the throughput measurement: 100 Mbit/s, one bit per clock. The
# generic receiver can only follow because both ends of the link share the
# clock inside the FPGA.
SPW_TXDIV_FAST = 0

# Memory A is laid out by the firmware: node A's DMA buffers (its private RAM
# is out of the DMA's reach) and the throughput report.
DMA_TX = BASE["MEM_A"] + 0x2000
DMA_RX = BASE["MEM_A"] + 0x2800
DMA_BUF_SIZE = 0x800
# Throughput report: bytes per command, then the clocks from the driver call
# to its return for each kind of transfer.
REPORT = BASE["MEM_A"] + 0x3F00
REPORT_WORDS = ["BYTES", "DMA_WRITE", "DMA_READ", "PIO_WRITE", "PIO_READ"]


def render_header() -> str:
    w = []
    w.append("/*")
    w.append(" * Copyright (C) 2026 Leonardo Capossio - bard0 design")
    w.append(" * SPDX-License-Identifier: Apache-2.0")
    w.append(" * Author: Leonardo Capossio - bard0 design - hello@bard0.com")
    w.append(" *")
    w.append(" * GENERATED from fpga/arty_a7/board_map.py by `python build.py fw`: do not edit.")
    w.append(" * Arty A7 board system address map and firmware protocol.")
    w.append(" */")
    w.append("#ifndef BOARD_MAP_H")
    w.append("#define BOARD_MAP_H")
    w.append("")
    for name, base, size in SLAVES:
        w.append(f"#define BOARD_{name}_BASE 0x{base:08X}u")
        w.append(f"#define BOARD_{name}_SIZE 0x{size:X}u")
    w.append("")
    w.append(f"#define BOARD_SYS_ID_VALUE      0x{SYS_ID_VALUE:08X}u")
    w.append(f"#define BOARD_SYS_VERSION_VALUE 0x{SYS_VERSION_VALUE:08X}u")
    for name, off in SYS_REGS.items():
        w.append(f"#define BOARD_SYS_{name} 0x{off:02X}u")
    w.append("")
    for name, off in SPW_REGS.items():
        w.append(f"#define BOARD_SPW_{name} 0x{off:02X}u")
    w.append(f"#define BOARD_SPW_CORE_ID_VALUE  0x{SPW_CORE_ID_VALUE:08X}u")
    w.append(f"#define BOARD_SPW_CTRL_AUTOSTART 0x{SPW_CTRL_AUTOSTART:X}u")
    w.append(f"#define BOARD_SPW_CTRL_LINKSTART 0x{SPW_CTRL_LINKSTART:X}u")
    w.append(f"#define BOARD_SPW_STATUS_RUNNING 0x{SPW_STATUS_RUNNING:X}u")
    w.append(f"#define BOARD_SPW_TXDIV          {SPW_TXDIV}u")
    w.append(f"#define BOARD_SPW_TXDIV_FAST     {SPW_TXDIV_FAST}u")
    w.append("")
    w.append(f"#define BOARD_DMA_TX       0x{DMA_TX:08X}u")
    w.append(f"#define BOARD_DMA_RX       0x{DMA_RX:08X}u")
    w.append(f"#define BOARD_DMA_BUF_SIZE 0x{DMA_BUF_SIZE:X}u")
    w.append(f"#define BOARD_REPORT       0x{REPORT:08X}u")
    for i, name in enumerate(REPORT_WORDS):
        w.append(f"#define BOARD_REPORT_{name} {i}u")
    w.append("")
    w.append(f"#define BOARD_FW_CMD_SELFTEST  0x{FW_CMD_SELFTEST:X}u")
    for name in ("IDLE", "RUNNING", "PASS", "FAIL"):
        w.append(f"#define BOARD_FW_STATE_{name} 0x{globals()['FW_STATE_' + name]:X}u")
    w.append("")
    for x in ("A", "B"):
        w.append(f"#define BOARD_NODE_{x}_LA  0x{NODE_LA[x]:02X}u")
        w.append(f"#define BOARD_NODE_{x}_KEY 0x{NODE_KEY[x]:02X}u")
    w.append("")
    w.append("#endif /* BOARD_MAP_H */")
    return "\n".join(w) + "\n"
