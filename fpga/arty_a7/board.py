# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Arty A7 board build helpers, used by build.py and the board tests.

Source lists, the firmware build (RV32I, sw/rmap_node.c + fw/main.c, packed
into a $readmemh image), the crossbar regeneration from the axiZero YAML and
the Vivado build / programming scripts. Paths are derived from the repository
root; nothing absolute is stored in the repository.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

BOARD = Path(__file__).resolve().parent
ROOT = BOARD.parents[1]
FCAPZ = ROOT / "third_party" / "fcapz"
SPW = ROOT / "third_party" / "spacewire_reloaded" / "rtl" / "verilog"
AXDZ = ROOT / "third_party" / "axidmaZero"
AXDZ_GEN = ROOT / "build" / "axidma"      # generated headers: build.py dma-headers

PART = "xc7a100tcsg324-1"
TOP = "arty_a7_rmap_top"
# The Arty's JTAG target as hw_server names it. Other boards on the same
# hw_server (or a different Arty) are selected with RMAP_HW_TARGET.
HW_TARGET_DEFAULT = "*/xilinx_tcf/Digilent/*"
FPGA_NAME = "xc7a100t"

FW_DIR = BOARD / "fw"
FW_OUT = ROOT / "build" / "fw"
FW_MEM = FW_OUT / "fw.mem"
FW_RAM_WORDS = 16384      # vex_cpu RAM_WORDS default (64 KB)
FW_CFLAGS = ["-march=rv32i", "-mabi=ilp32", "-O2", "-ffreestanding", "-fno-builtin",
             "-std=c99", "-Wall", "-Wextra", "-Werror", "-ffunction-sections",
             "-fdata-sections"]
RISCV_PREFIXES = ("riscv64-unknown-elf-", "riscv32-unknown-elf-", "riscv-none-elf-",
                  "riscv64-elf-", "riscv32-elf-")

XBAR_YAML = BOARD / "rmap_board_xbar.yaml"
# One RTL file per design in the YAML.
XBAR_V = [BOARD / "rtl" / f"{name}.v" for name in ("rmap_board_xbar", "rmap_board_regbus")]

RMAP_RTL = [ROOT / "rtl" / f for f in (
    "rmap_crc8.v", "rmap_axil_master.v", "rmap_sync_fifo.v", "rmap_burst_master.v",
    "rmap_target.v", "rmap_initiator.v", "rmap_rx_demux.v", "rmap_tx_arb.v", "rmap_node.v",
    "rmap_pio.v",
    "rmap_axil_regs.v", "rmap_node_axil.v")]
DMA_RTL = [ROOT / "rtl" / f for f in ("rmap_dma_adapt.v", "rmap_node_axil_dma.v")] + [
    AXDZ / "rtl" / f for f in (
        "axidmaz_fifo.v", "axidmaz_lite_mem.v", "axidmaz_lite_chan.v", "axidmaz_lite_tx.v",
        "axidmaz_lite_rx.v", "axidmaz_lite_core.v")]
DMA_INCLUDES = [AXDZ_GEN, AXDZ / "rtl"]
SPW_RTL = [SPW / f for f in (
    "syncdff.v", "spwram.v", "spwlink.v", "spwrecv.v", "spwrecvfront_generic.v",
    "spwrecvfront_fast.v", "spwxmit.v", "spwxmit_fast.v", "spwstream.v", "spw_axis_tx.v",
    "spw_axis_rx.v", "spw_axi_lite_regs.v", "spw_axi_top.v")]
VEX_RTL = [FCAPZ / "examples" / "common" / "vexriscv" / "vex_cpu.v",
           FCAPZ / "third_party" / "vexriscv" / "VexRiscv_Lite.v"]
BOARD_LINT_RTL = [BOARD / "rtl" / f for f in (
    "rmap_board_uart_tx.v", "rmap_board_regs.v", "rmap_board_ram.v", "rmap_board_axi2lite.v",
    "rmap_board_side.v")]
# rmap_board_sys and everything under it: vendor-neutral, simulated.
SYS_RTL = (RMAP_RTL + DMA_RTL + SPW_RTL + VEX_RTL + XBAR_V + BOARD_LINT_RTL
           + [BOARD / "rtl" / "rmap_board_sys.v"])
EJTAG_RTL = [FCAPZ / "rtl" / f for f in (
    "jtag_tap/jtag_tap_xilinx7.v", "fcapz_async_fifo.v", "fcapz_ejtagaxi.v",
    "fcapz_ejtagaxi_xilinx7.v")]
TOP_RTL = SYS_RTL + EJTAG_RTL + [BOARD / "rtl" / f"{TOP}.v"]
XDC = BOARD / "arty_a7.xdc"


def require_fcapz() -> None:
    if not (FCAPZ / "rtl" / "fcapz_ejtagaxi.v").exists():
        raise SystemExit("ERROR: third_party/fcapz is missing; run "
                         "`git submodule update --init`")


# ---------------------------------------------------------------------------
# Firmware
# ---------------------------------------------------------------------------

def riscv_prefix() -> str | None:
    env = os.environ.get("RISCV_PREFIX")
    for prefix in ([env] if env else RISCV_PREFIXES):
        if prefix and shutil.which(prefix + "gcc"):
            return prefix
    return None


def pack_mem(binary: bytes) -> str:
    if len(binary) % 4:
        binary += b"\x00" * (4 - len(binary) % 4)
    words = len(binary) // 4
    if words > FW_RAM_WORDS:
        raise SystemExit(f"ERROR: firmware is {words} words, the RAM holds {FW_RAM_WORDS}")
    return "".join(f"{struct.unpack_from('<I', binary, 4 * i)[0]:08x}\n" for i in range(words))


def build_firmware(prefix: str) -> Path:
    """Compile fw/main.c and the drivers with the fcapz VexRiscv boot code
    and link script (needs the axidmaZero headers in AXDZ_GEN); write build/fw/fw.mem (rewritten only on change)."""
    require_fcapz()
    common = FCAPZ / "examples" / "common" / "vexriscv" / "fw"
    FW_OUT.mkdir(parents=True, exist_ok=True)
    elf, binf = FW_OUT / "fw.elf", FW_OUT / "fw.bin"
    cmd = [prefix + "gcc", *FW_CFLAGS, "-nostdlib", f"-I{FW_DIR}", f"-I{ROOT / 'sw'}",
           f"-I{AXDZ_GEN}", f"-I{AXDZ / 'sw' / 'baremetal' / 'include'}",
           "-DAXDZ_PLATFORM_HEADER=<dma_port.h>",
           f"-Wl,-T,{common / 'link.ld'}", "-Wl,--build-id=none", "-Wl,--gc-sections",
           f"-Wl,-Map,{FW_OUT / 'fw.map'}", "-o", str(elf),
           str(common / "boot.S"), str(FW_DIR / "main.c"), str(ROOT / "sw" / "rmap_node.c"),
           str(ROOT / "sw" / "rmap_dma.c"),
           str(AXDZ / "sw" / "baremetal" / "src" / "axidmazero_lite.c"), "-lgcc"]
    print("+ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)
    subprocess.run([prefix + "objcopy", "-O", "binary", str(elf), str(binf)], check=True)
    text = pack_mem(binf.read_bytes())
    if not FW_MEM.exists() or FW_MEM.read_text() != text:
        FW_MEM.write_bytes(text.encode())
    print(f"firmware: {FW_MEM.relative_to(ROOT).as_posix()} "
          f"({len(text) // 9} words)", flush=True)
    return FW_MEM


def build_host_driver() -> Path:
    """The rmap_node and rmap_dma drivers with the test shims as a shared
    library for the host (the hardware test drives the nodes with it over
    JTAG; needs the axidmaZero headers in AXDZ_GEN), built with $CC or gcc for the platform of the Python that loads it."""
    cc = os.environ.get("CC") or "gcc"
    out = ROOT / "build" / "host"
    out.mkdir(parents=True, exist_ok=True)
    lib = out / ("rmap_driver" + (".dll" if os.name == "nt" else ".so"))
    cmd = [cc, "-shared", "-O1", "-std=c99", "-Wall", "-Wextra", "-Werror",
           f"-I{ROOT / 'sw'}", f"-I{ROOT / 'tests'}", "-DRMAP_NODE_PORT_HEADER=<cosim_port.h>",
           f"-I{AXDZ_GEN}", f"-I{AXDZ / 'sw' / 'baremetal' / 'include'}",
           "-DAXDZ_PLATFORM_HEADER=<cosim_dma_port.h>",
           str(ROOT / "sw" / "rmap_node.c"), str(ROOT / "tests" / "cosim_shim.c"),
           str(ROOT / "sw" / "rmap_dma.c"), str(ROOT / "tests" / "cosim_dma_shim.c"),
           str(AXDZ / "sw" / "baremetal" / "src" / "axidmazero_lite.c"),
           "-o", str(lib)]
    cmd += ["-static-libgcc"] if os.name == "nt" else ["-fPIC"]
    subprocess.run(cmd, check=True)
    return lib


# ---------------------------------------------------------------------------
# Crossbar (axiZero)
# ---------------------------------------------------------------------------

def yaml_digest() -> str:
    return hashlib.sha256(XBAR_YAML.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def xbar_digests_in_rtl() -> list[str | None]:
    """YAML digest recorded in each generated file."""
    found = [re.search(r"YAML sha256: ([0-9a-f]{64})", p.read_text(errors="replace"))
             for p in XBAR_V]
    return [m.group(1) if m else None for m in found]


def postprocess_xbar(raw: str, name: str) -> str:
    """Rename the generated modules into the namespace of design `name` (so
    they cannot clash with each other or with other axiZero output, e.g.
    fcapz's interconnect) and put the provenance header on top."""
    names = re.findall(r"^module\s+(\w+)", raw, re.M)
    top = re.search(r"^// Component : (\w+)", raw, re.M)
    if not top or top.group(1) not in names:
        raise SystemExit("ERROR: cannot find the top module of the generated crossbar")
    body = raw[raw.index("`timescale"):]
    for module in sorted(names, key=len, reverse=True):
        new = name if module == top.group(1) else f"{name}_{module}"
        body = re.sub(rf"\b{module}\b", new, body)
    gen = re.search(r"^// Generator : (.*)$", raw, re.M)
    git = re.search(r"^// Git hash  : (\w+)", raw, re.M)
    header = [
        "// Copyright (C) 2026 Leonardo Capossio - bard0 design",
        "// SPDX-License-Identifier: Apache-2.0",
        "// Author: Leonardo Capossio - bard0 design - hello@bard0.com",
        "//",
        "// GENERATED by `python build.py xbar` from fpga/arty_a7/rmap_board_xbar.yaml",
        "// with the axiZero crossbar generator: do not edit. Module names are",
        f"// prefixed with {name}_ and the top is named {name}.",
        f"// Generator : {gen.group(1) if gen else '?'}",
        f"// axiZero   : {git.group(1) if git else '?'}",
        f"// YAML sha256: {yaml_digest()}",
        "",
    ]
    return "\n".join(header) + body.replace("\r\n", "\n")


# ---------------------------------------------------------------------------
# Vivado
# ---------------------------------------------------------------------------

def vivado_build_tcl(out: Path, threads: int, fw_mem: Path) -> str:
    sources = " \\\n    ".join(f"{{{p.as_posix()}}}" for p in TOP_RTL)
    includes = " ".join(f"{{{p.as_posix()}}}" for p in [FCAPZ / "rtl", *DMA_INCLUDES])
    o = out.as_posix()
    return f"""\
# Generated by build.py board - Arty A7 bitstream for {TOP}.
set_param general.maxThreads {threads}
read_verilog {{
    {sources}
}}
read_xdc {{{XDC.as_posix()}}}
synth_design -top {TOP} -part {PART} -include_dirs {{{includes}}} \\
    -generic FW_MEM=\\"{fw_mem.as_posix()}\\"
opt_design
place_design
phys_opt_design
route_design
report_utilization -file {{{o}/utilization.rpt}}
report_utilization -hierarchical -file {{{o}/utilization_hier.rpt}}
report_timing_summary -max_paths 10 -file {{{o}/timing_summary.rpt}}
report_drc -file {{{o}/drc.rpt}}
write_bitstream -force {{{o}/{TOP}.bit}}
"""


def program_tcl(bitfile: Path, target: str) -> str:
    return f"""\
# Generated by build.py board-program.
open_hw_manager
connect_hw_server -url localhost:3121
set targets [get_hw_targets {{{target}}}]
if {{[llength $targets] != 1}} {{
    puts "ERROR: hw target pattern {target} matches [llength $targets] targets: $targets"
    exit 1
}}
open_hw_target [lindex $targets 0]
set dev [lindex [get_hw_devices {FPGA_NAME}*] 0]
if {{$dev eq ""}} {{
    puts "ERROR: no {FPGA_NAME} on [lindex $targets 0]"
    exit 1
}}
current_hw_device $dev
set_property PROGRAM.FILE {{{bitfile.as_posix()}}} $dev
program_hw_devices $dev
puts "programmed $dev on [lindex $targets 0]"
close_hw_target
disconnect_hw_server
"""
