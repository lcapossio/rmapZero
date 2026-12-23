#!/usr/bin/env python3
# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""rmapZero build, lint, regression and FPGA implementation entry point.

    python build.py lint      # Icarus -Wall + Verilator --lint-only -Wall, ruff
    python build.py test      # lint, then the cocotb regression (pytest, Icarus)
    python build.py all       # same as test
    python build.py coverage  # the regression under Verilator, code coverage of rtl/
    python build.py vivado    # lint, then out-of-context Vivado synth + P&R
    python build.py vivado --dry-run
    python build.py vivado --top rmap_node_axil --param PIO_ENABLE=0
    python build.py regs      # regenerate sw/rmap_node_regs.h from sw/regmap.py
    python build.py interop   # regenerate the gen740 interoperability corpus (C++23)

Arty A7 board (fpga/arty_a7, see its README):

    python build.py fw            # firmware -> build/fw/fw.mem, fw/board_map.h
    python build.py board         # lint, firmware, then the Vivado bitstream
    python build.py board-program # program the Arty over hw_server
    python build.py board-test    # hardware test over JTAG (fcapz EJTAG-AXI)
    python build.py xbar          # regenerate the crossbar (needs axiZero)

test and vivado lint first; --no-lint skips that (e.g. in CI, where lint is
its own job).

Tools are looked up on PATH. On Windows, --runner auto falls back to WSL for
tools that are not on the Windows PATH (and says so). The C compiler is $CC,
else gcc: lint compiles the driver with it, and the driver co-simulation
builds a shared library with it, so it must match the Python running the
tests (on Windows, a MinGW-w64 gcc such as the one shipped with Vitis).
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RTL = ROOT / "rtl"
SPW_DIR = ROOT / "third_party" / "spacewire_reloaded" / "rtl" / "verilog"

RTL_SOURCES = [
    "rtl/rmap_crc8.v",
    "rtl/rmap_axil_master.v",
    "rtl/rmap_sync_fifo.v",
    "rtl/rmap_burst_master.v",
    "rtl/rmap_target.v",
    "rtl/rmap_initiator.v",
    "rtl/rmap_rx_demux.v",
    "rtl/rmap_tx_arb.v",
    "rtl/rmap_node.v",
    "rtl/rmap_pio.v",
    "rtl/rmap_axil_regs.v",
    "rtl/rmap_node_axil.v",
]

# rmap_node_axil_dma: the DMA is axidmaZero's Lite core, whose generated
# headers go to build/axidma (`python build.py dma-headers`).
AXDZ_DIR = ROOT / "third_party" / "axidmaZero"
AXDZ_GEN = "build/axidma"
DMA_INCLUDES = [AXDZ_GEN, "third_party/axidmaZero/rtl"]
DMA_SOURCES = ["rtl/rmap_dma_adapt.v", "rtl/rmap_node_axil_dma.v"] + [
    f"third_party/axidmaZero/rtl/{name}" for name in (
        "axidmaz_fifo.v", "axidmaz_lite_mem.v", "axidmaz_lite_chan.v", "axidmaz_lite_tx.v",
        "axidmaz_lite_rx.v", "axidmaz_lite_core.v")]

SPW_SOURCES = [
    f"third_party/spacewire_reloaded/rtl/verilog/{name}" for name in (
        "syncdff.v", "spwram.v", "spwlink.v", "spwrecv.v",
        "spwrecvfront_generic.v", "spwrecvfront_fast.v", "spwxmit.v",
        "spwxmit_fast.v", "spwstream.v", "spw_axis_tx.v", "spw_axis_rx.v",
        "spw_axi_lite_regs.v", "spw_axi_top.v")
]

TB_SOURCES = ["tb/rmap_spw_pair_tb.v"]

C_SOURCES = ["sw/rmap_node.c"]
C_DMA_SOURCES = ["sw/rmap_dma.c"]
C_DMA_FLAGS = [f"-I{AXDZ_GEN}", "-Ithird_party/axidmaZero/sw/baremetal/include",
               "-DAXDZ_COHERENT"]
C_FLAGS = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-Wconversion",
           "-Wshadow", "-Wcast-align", "-Wstrict-prototypes"]

# Verilator lint tops: (top, parameter overrides).
LINT_TOPS = [
    ("rmap_node", {}),
    ("rmap_node", {"ADDR_WIDTH": 40, "VERIFY_BYTES": 16, "MAX_PATH": 31}),
    ("rmap_target", {"ADDR_WIDTH": 24}),
    ("rmap_target", {"ADDR_WIDTH": 3, "MEM_BURST": 256}),
    ("rmap_target", {"ADDR_WIDTH": 40, "MEM_BURST": 2}),
    ("rmap_initiator", {"MAX_PATH": 1}),
    ("rmap_rx_demux", {}),
    ("rmap_tx_arb", {}),
    ("rmap_node_axil", {}),
    ("rmap_node_axil", {"PIO_ENABLE": 0}),
    ("rmap_node_axil", {"MEM_BURST": 16}),
    ("rmap_node_axil", {"ADDR_WIDTH": 40, "VERIFY_BYTES": 64, "MAX_PATH": 31,
                        "PIO_DEPTH_LOG2": 10}),
    ("rmap_node_axil", {"MAX_PATH": 1, "PIO_DEPTH_LOG2": 2}),
]
DMA_LINT_TOPS = [
    ("rmap_dma_adapt", {}),
    ("rmap_node_axil_dma", {}),
    ("rmap_node_axil_dma", {"DMA_MAX_LEN": 256, "DMA_MAX_BURST": 4, "DMA_OUTSTANDING": 2,
                            "ADDR_WIDTH": 40, "MEM_BURST": 8}),
    ("rmap_node_axil_dma", {"DMA_MAX_LEN": 65532, "DMA_MAX_BURST": 32}),
]

VIVADO_DEFAULT_PART = "xc7a100tcsg324-1"


def is_windows() -> bool:
    return platform.system().lower() == "windows"


def run(args: list[str], *, cwd: Path = ROOT) -> None:
    print("+ " + " ".join(str(a) for a in args), flush=True)
    result = subprocess.run([str(a) for a in args], cwd=cwd)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def wsl_available() -> bool:
    if not is_windows() or shutil.which("wsl") is None:
        return False
    result = subprocess.run(["wsl", "-l", "-q"], capture_output=True, text=True)
    return result.returncode == 0 and bool(result.stdout.replace("\x00", "").strip())


def wsl_path(path: Path) -> str:
    result = subprocess.run(["wsl", "-e", "wslpath", "-a", str(path)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit("ERROR: could not translate the repository path for WSL")
    return result.stdout.strip()


def run_in_wsl(command: str) -> None:
    full = f"cd {shlex.quote(wsl_path(ROOT))} && {command}"
    run(["wsl", "-e", "bash", "-lc", full])


def resolve_runner(runner: str, tools: list[str]) -> str:
    """Pick local or WSL execution for a set of required tools."""
    missing = [t for t in tools if shutil.which(t) is None]
    if runner == "local":
        if missing:
            raise SystemExit(f"ERROR: required tool(s) not found on PATH: {', '.join(missing)}")
        return "local"
    if runner == "wsl":
        if not wsl_available():
            raise SystemExit("ERROR: --runner wsl requested but no WSL distribution is available")
        return "wsl"
    if not missing:
        return "local"
    if wsl_available():
        print(f"NOTE: {', '.join(missing)} not found on PATH; running through WSL", flush=True)
        return "wsl"
    raise SystemExit(f"ERROR: required tool(s) not found on PATH: {', '.join(missing)}")


def c_compiler() -> str:
    return os.environ.get("CC", "gcc")


def regmap():
    sys.path.insert(0, str(ROOT / "sw"))
    import regmap as rm  # sw/regmap.py
    return rm


def require_submodule() -> None:
    if not (SPW_DIR / "spw_axi_top.v").exists():
        raise SystemExit("ERROR: third_party/spacewire_reloaded is missing; run "
                         "`git submodule update --init`")


def dma_headers() -> None:
    """axidmaZero's generated headers, in build/axidma. -B: no bytecode in
    the submodule."""
    gen = AXDZ_DIR / "scripts" / "gen_abi.py"
    if not gen.exists():
        raise SystemExit("ERROR: third_party/axidmaZero is missing; run "
                         "`git submodule update --init`")
    (ROOT / AXDZ_GEN).mkdir(parents=True, exist_ok=True)
    run([sys.executable, "-B", gen, "--out", ROOT / AXDZ_GEN])


def board():
    sys.path.insert(0, str(ROOT / "fpga" / "arty_a7"))
    import board as b  # fpga/arty_a7/board.py
    return b


def pf_board():
    sys.path.insert(0, str(ROOT / "fpga" / "polarfire_disco"))
    import pf_board as pf  # fpga/polarfire_disco/pf_board.py
    return pf


def board_map():
    sys.path.insert(0, str(ROOT / "fpga" / "arty_a7"))
    import board_map as bm  # fpga/arty_a7/board_map.py
    return bm


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------

def lint_local() -> None:
    require_submodule()
    print("== Icarus Verilog -Wall (Verilog-2001): RTL ==", flush=True)
    run(["iverilog", "-g2001", "-Wall", "-tnull", *RTL_SOURCES])
    print("== Icarus Verilog -Wall (Verilog-2001): integration bench ==", flush=True)
    # The bench pulls in spacewire_reloaded, whose own lint lives in that
    # repository; this only checks that the bench elaborates cleanly.
    run(["iverilog", "-g2001", "-tnull", "-s", "rmap_spw_pair_tb",
         *RTL_SOURCES, *SPW_SOURCES, *TB_SOURCES])
    for top, params in LINT_TOPS:
        label = top + "".join(f" {k}={v}" for k, v in params.items())
        print(f"== Verilator --lint-only -Wall: {label} ==", flush=True)
        run(["verilator", "--lint-only", "-Wall", "--top-module", top,
             *[f"-G{k}={v}" for k, v in params.items()], *RTL_SOURCES])
    dma_headers()
    inc = [f"-I{d}" for d in DMA_INCLUDES]
    print("== Icarus Verilog -Wall (Verilog-2001): DMA node ==", flush=True)
    run(["iverilog", "-g2001", "-Wall", "-tnull", "-s", "rmap_node_axil_dma", *inc,
         *RTL_SOURCES, *DMA_SOURCES])
    for top, params in DMA_LINT_TOPS:
        label = top + "".join(f" {k}={v}" for k, v in params.items())
        print(f"== Verilator --lint-only -Wall: {label} ==", flush=True)
        run(["verilator", "--lint-only", "-Wall", "--top-module", top, *inc,
             *[f"-G{k}={v}" for k, v in params.items()], *RTL_SOURCES, *DMA_SOURCES])
    print("== Register header up to date ==", flush=True)
    rm = regmap()
    if (ROOT / rm.HEADER_PATH).read_bytes().decode("utf-8") != rm.render_header():
        raise SystemExit(f"ERROR: {rm.HEADER_PATH} is stale: run `python build.py regs`")
    print(f"== C driver: {c_compiler()} {' '.join(C_FLAGS)} ==", flush=True)
    run([c_compiler(), *C_FLAGS, "-Isw", "-fsyntax-only", *C_SOURCES])
    run([c_compiler(), *C_FLAGS, "-Isw", *C_DMA_FLAGS, "-fsyntax-only", *C_DMA_SOURCES])
    lint_board()
    print("== Python: ruff check (ruff.toml) ==", flush=True)
    run(["ruff", "check", "."])
    print("LINT PASSED", flush=True)


def lint_board() -> None:
    b, bm = board(), board_map()
    b.require_fcapz()
    rel = [p.relative_to(ROOT).as_posix() for p in b.BOARD_LINT_RTL]
    print("== Icarus Verilog -Wall (Verilog-2001): board RTL ==", flush=True)
    run(["iverilog", "-g2001", "-Wall", "-tnull", "-s", "rmap_board_side",
         *[f"-I{d}" for d in DMA_INCLUDES], *rel, *RTL_SOURCES, *DMA_SOURCES, *SPW_SOURCES])
    for top in ("rmap_board_regs", "rmap_board_ram", "rmap_board_axi2lite"):
        print(f"== Verilator --lint-only -Wall: {top} ==", flush=True)
        run(["verilator", "--lint-only", "-Wall", "--top-module", top, *rel[:4]])
    print("== Board system elaborates (VexRiscv, crossbar, two nodes) ==", flush=True)
    run(["iverilog", "-g2001", "-tnull", "-s", "rmap_board_sys", *[f"-I{d}" for d in DMA_INCLUDES],
         *[p.relative_to(ROOT).as_posix() for p in b.SYS_RTL]])
    pf = pf_board()
    print("== PolarFire Discovery Kit top elaborates ==", flush=True)
    run(["iverilog", "-g2001", "-Wall", "-tnull", "-s", pf.TOP, *[f"-I{d}" for d in DMA_INCLUDES],
         *[p.relative_to(ROOT).as_posix() for p in pf.lint_sources(b)]])
    print("== Board crossbar matches its YAML ==", flush=True)
    if set(b.xbar_digests_in_rtl()) != {b.yaml_digest()}:
        raise SystemExit("ERROR: the crossbar RTL in fpga/arty_a7/rtl is stale: run "
                         "`python build.py xbar`")
    print("== Board firmware header up to date ==", flush=True)
    if (ROOT / bm.HEADER_PATH).read_bytes().decode("utf-8") != bm.render_header():
        raise SystemExit(f"ERROR: {bm.HEADER_PATH} is stale: run `python build.py fw`")


def cmd_lint(args: argparse.Namespace) -> None:
    where = resolve_runner(args.runner, ["iverilog", "verilator", c_compiler(), "ruff"])
    if where == "wsl":
        run_in_wsl("python3 build.py lint --runner local")
    else:
        lint_local()


# ---------------------------------------------------------------------------
# test
# ---------------------------------------------------------------------------

def lint_gate(args: argparse.Namespace) -> None:
    if args.no_lint:
        print("NOTE: lint skipped (--no-lint)", flush=True)
    else:
        cmd_lint(args)


def cmd_test(args: argparse.Namespace) -> None:
    require_submodule()
    lint_gate(args)
    # GHDL synthesises OpenRMAP for the openrmap bench ($GHDL overrides PATH).
    tools = ["iverilog", "vvp"] + ([] if os.environ.get("GHDL") else ["ghdl"])
    where = resolve_runner(args.runner, tools)
    extra = []
    if args.k:
        extra += ["-k", args.k]
    if args.verbose:
        extra += ["-v"]
    if args.shard:
        extra += ["--shard", args.shard]
    if where == "wsl":
        quoted = " ".join(shlex.quote(e) for e in extra)
        run_in_wsl(f"python3 -m pytest tests {quoted}".strip())
    else:
        run([sys.executable, "-m", "pytest", "tests", *extra])


# ---------------------------------------------------------------------------
# vivado
# ---------------------------------------------------------------------------

def vivado_tcl(top: str, part: str, period_ns: float, threads: int, out: Path,
               params: dict[str, str]) -> str:
    dma = top == "rmap_node_axil_dma"
    sources = " ".join(f"{{{(ROOT / s).as_posix()}}}"
                       for s in RTL_SOURCES + (DMA_SOURCES if dma else []))
    includes = " -include_dirs {" + " ".join(
        f"{{{(ROOT / d).as_posix()}}}" for d in DMA_INCLUDES) + "}" if dma else ""
    generics = "".join(f" -generic {k}={v}" for k, v in params.items())
    rpt = out.as_posix()
    return f"""\
# Generated by build.py - out-of-context implementation of {top}.
set_param general.maxThreads {threads}
read_verilog {sources}
synth_design -top {top} -part {part} -mode out_of_context{includes}{generics}
create_clock -name clk -period {period_ns} [get_ports clk]
opt_design
place_design
route_design
report_utilization -file {{{rpt}/utilization.rpt}}
report_utilization -hierarchical -file {{{rpt}/utilization_hier.rpt}}
report_timing_summary -max_paths 5 -file {{{rpt}/timing_summary.rpt}}
"""


def summarise_vivado(out: Path, period_ns: float) -> None:
    util = (out / "utilization.rpt").read_text(errors="replace")
    timing = (out / "timing_summary.rpt").read_text(errors="replace")

    def cell(name: str) -> str:
        m = re.search(rf"\|\s*{re.escape(name)}\s*\|\s*([\d.]+)\s*\|", util)
        return m.group(1) if m else "?"

    m = re.search(r"WNS\(ns\)\s+TNS\(ns\).*?\n\s*-+.*?\n\s*(-?[\d.]+)", timing, re.S)
    wns = float(m.group(1)) if m else None
    print("== Vivado out-of-context results ==")
    print(f"  Slice LUTs      : {cell('Slice LUTs')}")
    print(f"  Slice Registers : {cell('Slice Registers')}")
    print(f"  Block RAM Tile  : {cell('Block RAM Tile')}")
    print(f"  DSPs            : {cell('DSPs')}")
    if wns is not None:
        fmax = 1000.0 / (period_ns - wns)
        print(f"  WNS @ {1000.0 / period_ns:.0f} MHz   : {wns:+.3f} ns -> Fmax ~{fmax:.0f} MHz")
    print(f"  Reports in {out.relative_to(ROOT).as_posix()}/")


def parse_params(items: list[str]) -> dict[str, str]:
    params = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not (sep and re.fullmatch(r"[A-Za-z_]\w*", name) and re.fullmatch(r"\d+", value)):
            raise SystemExit(f"ERROR: --param expects NAME=INTEGER, got {item!r}")
        params[name] = value
    return params


def cmd_vivado(args: argparse.Namespace) -> None:
    params = parse_params(args.param)
    out = ROOT / "vivado" / (args.top + "".join(f"_{k}-{v}" for k, v in params.items()))
    period_ns = round(1000.0 / args.clock_mhz, 3)
    threads = max(1, (os.cpu_count() or 2) // 2)
    tcl = vivado_tcl(args.top, args.part, period_ns, threads, out, params)
    tcl_path = out / "run.tcl"
    cmd = ["vivado", "-mode", "batch", "-nojournal", "-log", (out / "vivado.log").as_posix(),
           "-source", tcl_path.as_posix()]
    if not args.dry_run:
        lint_gate(args)
    if args.dry_run:
        print(f"DRY RUN: would write {tcl_path.relative_to(ROOT).as_posix()}:")
        print(tcl)
        print("DRY RUN: would run: " + " ".join(cmd))
        if shutil.which("vivado") is None:
            print("NOTE: vivado is not on PATH")
        return
    vivado = shutil.which("vivado")
    if vivado is None:
        raise SystemExit("ERROR: required tool not found on PATH: vivado")
    out.mkdir(parents=True, exist_ok=True)
    tcl_path.write_text(tcl)
    # Use the resolved path: on Windows vivado is a .bat, which process
    # creation does not find by bare name.
    run([vivado, *cmd[1:]], cwd=out)
    summarise_vivado(out, period_ns)


def write_board_header() -> None:
    bm = board_map()
    path = ROOT / bm.HEADER_PATH
    text = bm.render_header()
    if not path.exists() or path.read_bytes().decode("utf-8") != text:
        path.write_bytes(text.encode("utf-8"))
        print(f"wrote {bm.HEADER_PATH}")


def cmd_fw(args: argparse.Namespace) -> None:
    write_board_header()
    b = board()
    prefix = b.riscv_prefix() if args.runner != "wsl" else None
    if prefix:
        dma_headers()
        b.build_firmware(prefix)
        return
    if args.runner == "local" or not wsl_available():
        raise SystemExit("ERROR: no RISC-V gcc found (set RISCV_PREFIX, e.g. "
                         "riscv64-unknown-elf-, or put one on PATH)")
    print("NOTE: no RISC-V gcc on PATH; building the firmware through WSL", flush=True)
    run_in_wsl("python3 build.py fw --runner local")


def cmd_xbar(args: argparse.Namespace) -> None:
    b = board()
    axizero = os.environ.get("AXIZERO_DIR")
    if not axizero or not (Path(axizero) / "scripts" / "axizero.py").exists():
        raise SystemExit("ERROR: set AXIZERO_DIR to an axiZero checkout "
                         "(https://github.com/lcapossio/axiZero)")
    out = ROOT / "build" / "xbar"
    out.mkdir(parents=True, exist_ok=True)
    for v in b.XBAR_V:
        (out / v.name).unlink(missing_ok=True)   # else the generator asks
    if args.runner == "wsl" or (args.runner == "auto" and is_windows()
                                and shutil.which("sbt") is None and wsl_available()):
        print("NOTE: running the axiZero generator through WSL", flush=True)
        run(["wsl", "-e", "bash", "-lc",
             f"cd {shlex.quote(wsl_path(Path(axizero)))} && python3 scripts/axizero.py generate "
             f"{shlex.quote(wsl_path(b.XBAR_YAML))} --output {shlex.quote(wsl_path(out))}"])
    else:
        run([sys.executable, "scripts/axizero.py", "generate", b.XBAR_YAML, "--output", out],
            cwd=Path(axizero))
    for v in b.XBAR_V:
        raw = (out / v.name).read_bytes().decode("utf-8")
        v.write_bytes(b.postprocess_xbar(raw, v.stem).encode("utf-8"))
        # The generator also leaves a copy in the axiZero checkout; keep it clean.
        (Path(axizero) / "generated" / v.name).unlink(missing_ok=True)
        print(f"wrote {v.relative_to(ROOT).as_posix()}")


def cmd_board(args: argparse.Namespace) -> None:
    b = board()
    b.require_fcapz()
    vivado = shutil.which("vivado")
    if vivado is None:
        raise SystemExit("ERROR: required tool not found on PATH: vivado")
    lint_gate(args)
    cmd_fw(args)
    out = ROOT / "vivado" / "arty_a7"
    threads = max(1, (os.cpu_count() or 2) // 2)
    tcl_path = out / "build.tcl"
    out.mkdir(parents=True, exist_ok=True)
    tcl_path.write_text(b.vivado_build_tcl(out, threads, b.FW_MEM))
    run([vivado, "-mode", "batch", "-nojournal", "-log", (out / "vivado.log").as_posix(),
         "-source", tcl_path.as_posix()], cwd=out)
    summarise_vivado(out, 10.0)
    print(f"  Bitstream: {(out / (b.TOP + '.bit')).relative_to(ROOT).as_posix()}")


def cmd_polarfire(args: argparse.Namespace) -> None:
    b, pf = board(), pf_board()
    b.require_fcapz()          # the VexRiscv sources come from fcapz
    libero = pf.find_libero()
    if libero is None:
        raise SystemExit("ERROR: libero not found: put it on PATH or set LIBERO_DIR")
    lint_gate(args)
    cmd_fw(args)
    out = ROOT / "build" / "libero"
    out.mkdir(parents=True, exist_ok=True)
    tcl_path = out / "build.tcl"
    pf.flatten_dma(out, b)
    tcl_path.write_text(pf.libero_build_tcl(out, b.FW_MEM, b))
    run([libero, f"SCRIPT:{tcl_path.as_posix()}", f"LOGFILE:{(out / 'libero.log').as_posix()}"],
        cwd=out)
    print(f"  Project: {(out / pf.PROJECT).relative_to(ROOT).as_posix()}")


def cmd_board_program(args: argparse.Namespace) -> None:
    b = board()
    bit = ROOT / "vivado" / "arty_a7" / f"{b.TOP}.bit"
    if not bit.exists():
        raise SystemExit("ERROR: no bitstream: run `python build.py board` first")
    vivado = shutil.which("vivado")
    if vivado is None:
        raise SystemExit("ERROR: required tool not found on PATH: vivado")
    target = os.environ.get("RMAP_HW_TARGET", b.HW_TARGET_DEFAULT)
    out = bit.parent
    tcl_path = out / "program.tcl"
    tcl_path.write_text(b.program_tcl(bit, target))
    run([vivado, "-mode", "batch", "-nojournal", "-log", (out / "program.log").as_posix(),
         "-source", tcl_path.as_posix()], cwd=out)


def cmd_board_test(args: argparse.Namespace) -> None:
    extra = ["-v"] if args.verbose else []
    if args.k:
        extra += ["-k", args.k]
    dma_headers()              # for the host driver library
    env = dict(os.environ, RMAP_HW="1")
    cmd = [sys.executable, "-m", "pytest", "--rootdir", str(ROOT), "-p", "no:cacheprovider",
           str(board().BOARD / "test_board_hw.py"), *extra]
    print("+ " + " ".join(cmd), flush=True)
    # The fcapz transport starts Vivado tools, which leave files in the
    # working directory: run from the (untracked) build directory.
    out = ROOT / "build" / "board_test"
    out.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(cmd, cwd=out, env=env)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def cmd_regs(args: argparse.Namespace) -> None:
    rm = regmap()
    path = ROOT / rm.HEADER_PATH
    path.write_bytes(rm.render_header().encode("utf-8"))
    print(f"wrote {rm.HEADER_PATH}")


def cmd_interop(args: argparse.Namespace) -> None:
    """Regenerate tests/interop/gen740_corpus.json with gen740/spw_rmap
    (needs a C++23 g++, $CXX; on Windows, WSL's)."""
    cxx = os.environ.get("CXX") or "g++"
    if args.runner == "local" or (args.runner == "auto" and not is_windows()
                                  and shutil.which(cxx)):
        run([sys.executable, ROOT / "tests" / "interop" / "gen_corpus.py"])
        return
    if not wsl_available():
        raise SystemExit("ERROR: no C++23 compiler found (set CXX or put g++ on PATH)")
    print("NOTE: building the interoperability corpus through WSL", flush=True)
    run_in_wsl("python3 build.py interop --runner local")


COVERAGE_DIR = ROOT / "sim_build" / "coverage"
COVERAGE_WAIVERS = ROOT / "tests" / "coverage_waivers.txt"
COVERAGE_TYPES = ("line", "branch", "expr", "toggle")
VERILATOR_FOR_COVERAGE = (5, 46)    # cocotb 2.0 needs 5.036; coverage point types, 5.046


def coverage_points(dat: Path) -> dict[tuple, int]:
    """Points of rtl/ in a Verilator coverage.dat, folded over instances
    (key h) and parameter sets (key page): {point key: count}."""
    points: dict[tuple, int] = {}
    for line in dat.read_text(encoding="latin-1").splitlines():
        if not line.startswith("C '"):
            continue
        body, count = line[3:].rsplit("' ", 1)
        fields = dict(f.split("\x02", 1) for f in body.split("\x01") if f)
        if Path(fields.get("f", "")).parent != RTL:
            continue
        fields.pop("h", None)
        fields.pop("page", None)
        key = tuple(sorted(fields.items()))
        points[key] = points.get(key, 0) + int(count)
    return points


def coverage_missed(points: dict[tuple, int]) -> list[tuple[str, int, str, str]]:
    """Points never hit, all types but toggle: (file, line, type, point)."""
    missed = []
    for key, count in points.items():
        f = dict(key)
        if count == 0 and f["t"] != "toggle":
            missed.append((Path(f["f"]).name, int(f["l"]), f["t"], f.get("o", "")))
    return sorted(missed)


def coverage_check(missed: list[tuple[str, int, str, str]]) -> list[str]:
    """Compare the points never hit with tests/coverage_waivers.txt, matched
    on file, type, point and source line text (not the line number, so edits
    elsewhere do not break it). Returns the mismatches: points missed but not
    waived, and waivers that no longer match a missed point."""
    def norm(s: str) -> str:
        return " | ".join(" ".join(part.split()) for part in s.split(" | "))

    def key(name: str, line: int, t: str, what: str) -> str:
        src = (RTL / name).read_text().splitlines()[line - 1]
        return norm(f"{name} | {t} | {what} | {src}")

    waived = [norm(ln) for ln in COVERAGE_WAIVERS.read_text().splitlines()
              if ln.strip() and not ln.startswith("#")]
    got = {key(*m): m for m in missed}
    errors = [f"not covered: rtl/{m[0]}:{m[1]} {m[2]} {m[3]}"
              for k, m in got.items() if k not in waived]
    errors += [f"waived but not missed (covered now, or its source changed): {k}"
               for k in waived if k not in got]
    errors += [f"waived twice: {k}" for k in sorted(set(waived)) if waived.count(k) > 1]
    return errors


def coverage_report(points: dict[tuple, int]) -> str:
    """Per-type and per-file hit counts, then every point never hit (all
    types but toggle)."""
    table: dict[tuple[str, str], list[int]] = {}
    for key, count in points.items():
        f = dict(key)
        entry = table.setdefault((f["t"], Path(f["f"]).name), [0, 0])
        entry[0] += count > 0
        entry[1] += 1
    missed = coverage_missed(points)
    out = []
    for t in COVERAGE_TYPES:
        rows = sorted((name, hn) for (tt, name), hn in table.items() if tt == t)
        hit, total = sum(h for _, (h, _) in rows), sum(n for _, (_, n) in rows)
        out.append(f"{t}: {hit}/{total} ({100 * hit / max(total, 1):.1f} %)")
        out += [f"    {name:22} {h:6}/{n:<6} {100 * h / n:5.1f} %" for name, (h, n) in rows]
    out.append("never hit (line, branch, expr):")
    out += [f"    rtl/{name}:{line} {t} {what}" for name, line, t, what in missed]
    return "\n".join(out) + "\n"


def cmd_coverage(args: argparse.Namespace) -> None:
    """Run the regression under Verilator (5.046 or later) with coverage, merge the benches'
    coverage.dat and summarise rtl/ (sim_build/coverage/). CI splits it:
    --shard K/N runs part K and leaves shard_K_of_N.dat, --merge DIR reports
    on the N parts."""
    require_submodule()
    tools = ["verilator", "verilator_coverage"]
    if not args.merge and not os.environ.get("GHDL"):
        tools.append("ghdl")        # for the openrmap bench; merging runs none
    if resolve_runner(args.runner, tools) == "wsl":
        opts = "".join(f" {o} {shlex.quote(v)}" for o, v in
                       (("-k", args.k), ("--shard", args.shard), ("--merge", args.merge)) if v)
        run_in_wsl(f"python3 build.py coverage --runner local{opts}")
        return
    ver = subprocess.run(["verilator", "--version"], capture_output=True, text=True).stdout
    m = re.search(r"Verilator (\d+)\.(\d+)", ver)
    if not m or (int(m[1]), int(m[2])) < VERILATOR_FOR_COVERAGE:
        raise SystemExit(f"ERROR: coverage needs Verilator 5.046 or later (found: {ver.strip()})")
    COVERAGE_DIR.mkdir(parents=True, exist_ok=True)
    if args.merge:
        coverage_summary(coverage_shards(Path(args.merge)), "parts", bool(args.k))
        return
    for old in (ROOT / "sim_build").glob("verilator_*/coverage.dat"):
        old.unlink()
    # The board bench is left out: it needs the RISC-V firmware and fcapz,
    # and its RMAP node is exercised by the other benches.
    cmd = [sys.executable, "-m", "pytest", "tests/test_sim.py", "-k", args.k or "not board"]
    if args.shard:
        cmd += ["--shard", args.shard]
    print("+ SIM=verilator " + " ".join(cmd), flush=True)
    if subprocess.run(cmd, cwd=ROOT, env={**os.environ, "SIM": "verilator"}).returncode:
        raise SystemExit("ERROR: the regression failed under Verilator")
    dats = sorted((ROOT / "sim_build").glob("verilator_*/coverage.dat"))
    if args.shard:
        out = COVERAGE_DIR / f"shard_{args.shard.replace('/', '_of_')}.dat"
        run(["verilator_coverage", "--write", out, *dats])
    else:
        coverage_summary(dats, "benches", bool(args.k))


def coverage_shards(folder: Path) -> list[Path]:
    """The shard_K_of_N.dat files of a split run; all N must be there."""
    found = {p.name: p for p in folder.glob("shard_*_of_*.dat")}
    totals = {name.rsplit("_", 1)[1] for name in found}
    if len(totals) != 1:
        raise SystemExit(f"ERROR: expected the parts of one split run in {folder}, "
                         f"found: {sorted(found) or 'none'}")
    n = int(totals.pop().removesuffix(".dat"))
    missing = [name for name in (f"shard_{k}_of_{n}.dat" for k in range(1, n + 1))
               if name not in found]
    if missing:
        raise SystemExit(f"ERROR: missing in {folder}: {', '.join(missing)}")
    return sorted(found.values())


def coverage_summary(dats: list[Path], what: str, subset: bool) -> None:
    """Merge dats, write the report and check it against the waivers."""
    merged = COVERAGE_DIR / "merged.dat"
    run(["verilator_coverage", "--write", merged, *dats])
    points = coverage_points(merged)
    report = coverage_report(points)
    (COVERAGE_DIR / "summary.txt").write_text(report)
    run(["verilator_coverage", "--annotate", COVERAGE_DIR / "annotated", "--annotate-min", "1",
         merged])
    print(f"\nCoverage of rtl/ over {len(dats)} {what} "
          f"({COVERAGE_DIR.relative_to(ROOT).as_posix()}/summary.txt, annotated/):\n" + report)
    waivers = COVERAGE_WAIVERS.relative_to(ROOT).as_posix()
    if subset:
        print(f"NOTE: {waivers} not checked (-k runs a subset)", flush=True)
        return
    errors = coverage_check(coverage_missed(points))
    if errors:
        raise SystemExit(f"ERROR: coverage does not match {waivers}:\n  " + "\n  ".join(errors))
    print(f"Every point missed is waived in {waivers}.", flush=True)


# ---------------------------------------------------------------------------
# ci-scope
# ---------------------------------------------------------------------------

def docs_only(files: list[str]) -> bool:
    """True if every changed file is documentation (docs/ or Markdown)."""
    return bool(files) and all(f.startswith("docs/") or f.endswith(".md") for f in files)


def cmd_ci_scope(args: argparse.Namespace) -> None:
    """Print full=false if only documentation changed since the commit base,
    full=true otherwise, also when that cannot be told."""
    r = subprocess.run(["git", "diff", "--name-only", "--no-renames", f"{args.base}...HEAD"],
                       cwd=ROOT, capture_output=True, text=True)
    full = r.returncode != 0 or not docs_only(r.stdout.splitlines())
    print(f"full={'true' if full else 'false'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    runner_help = "auto (default): local tools, WSL fallback on Windows; local; wsl"

    p = sub.add_parser("lint", help="lint the RTL")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.set_defaults(func=cmd_lint)

    for name, text in (("test", "lint, then run the cocotb regression"),
                       ("all", "same as test")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto",
                       help=runner_help)
        p.add_argument("-k", help="pytest -k expression (e.g. target, spw_pair)")
        p.add_argument("-v", "--verbose", action="store_true")
        p.add_argument("--no-lint", action="store_true", help="skip the lint step")
        p.add_argument("--shard", metavar="K/N", help="run part K of N of the tests")
        p.set_defaults(func=cmd_test)

    p = sub.add_parser("coverage", help="regression under Verilator with code coverage of rtl/")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.add_argument("-k", help="pytest -k expression (default: every bench but board)")
    part = p.add_mutually_exclusive_group()
    part.add_argument("--shard", metavar="K/N",
                      help="run part K of N; writes sim_build/coverage/shard_K_of_N.dat")
    part.add_argument("--merge", metavar="DIR", help="report on the shard_*.dat files in DIR")
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser("ci-scope", help="tell whether more than documentation changed")
    p.add_argument("base", help="commit to compare HEAD with")
    p.set_defaults(func=cmd_ci_scope)

    p = sub.add_parser("regs", help="regenerate sw/rmap_node_regs.h from sw/regmap.py")
    p.set_defaults(func=cmd_regs)

    p = sub.add_parser("dma-headers", help="generate axidmaZero's headers into build/axidma")
    p.set_defaults(func=lambda args: dma_headers())


    p = sub.add_parser("interop", help="regenerate the gen740 interoperability corpus")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.set_defaults(func=cmd_interop)

    p = sub.add_parser("fw", help="build the Arty A7 board firmware")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.set_defaults(func=cmd_fw)

    p = sub.add_parser("xbar", help="regenerate the board crossbar from its YAML (axiZero)")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.set_defaults(func=cmd_xbar)

    p = sub.add_parser("board", help="lint, firmware, then the Arty A7 bitstream")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.add_argument("--no-lint", action="store_true", help="skip the lint step")
    p.set_defaults(func=cmd_board)

    p = sub.add_parser("board-program", help="program the Arty A7 (RMAP_HW_TARGET selects it)")
    p.set_defaults(func=cmd_board_program)

    p = sub.add_parser("board-test", help="run the hardware test on a programmed Arty A7")
    p.add_argument("-k", help="pytest -k expression")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_board_test)

    p = sub.add_parser("polarfire", help="lint, firmware, then the PolarFire SoC Discovery Kit "
                       "build (Libero SoC)")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto", help=runner_help)
    p.add_argument("--no-lint", action="store_true", help="skip the lint step")
    p.set_defaults(func=cmd_polarfire)

    p = sub.add_parser("vivado", help="lint, then out-of-context Vivado implementation")
    p.add_argument("--top", default="rmap_node")
    p.add_argument("--part", default=VIVADO_DEFAULT_PART)
    p.add_argument("--clock-mhz", type=float, default=100.0)
    p.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                   help="top-level parameter override (repeatable)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--runner", choices=["auto", "local", "wsl"], default="auto",
                   help="runner for the lint step: " + runner_help)
    p.add_argument("--no-lint", action="store_true", help="skip the lint step")
    p.set_defaults(func=cmd_vivado)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
