# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""pytest entry point: builds and runs each cocotb regression with Icarus.

Run through `python build.py test`, or directly with `python -m pytest tests`.
Build products go to sim_build/<bench>/ at the repository root (untracked).
With SIM=verilator (`python build.py coverage`) the benches are built with
coverage into sim_build/verilator_<bench>/, each writing its coverage.dat.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cocotb_tools.runner import get_results, get_runner

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
RTL = ROOT / "rtl"
SW = ROOT / "sw"
SPW = ROOT / "third_party" / "spacewire_reloaded" / "rtl" / "verilog"

RMAP_SOURCES = [RTL / f for f in (
    "rmap_crc8.v",
    "rmap_axil_master.v",
    "rmap_sync_fifo.v",
    "rmap_burst_master.v",
    "rmap_target.v",
    "rmap_initiator.v",
    "rmap_rx_demux.v",
    "rmap_tx_arb.v",
    "rmap_node.v",
)]

TARGET_SOURCES = RMAP_SOURCES[:5]          # up to rmap_target.v

AXIL_SOURCES = RMAP_SOURCES + [RTL / f for f in (
    "rmap_pio.v",
    "rmap_axil_regs.v",
    "rmap_node_axil.v",
)]

SPW_SOURCES = [SPW / f for f in (
    "syncdff.v",
    "spwram.v",
    "spwlink.v",
    "spwrecv.v",
    "spwrecvfront_generic.v",
    "spwrecvfront_fast.v",
    "spwxmit.v",
    "spwxmit_fast.v",
    "spwstream.v",
    "spw_axis_tx.v",
    "spw_axis_rx.v",
    "spw_axi_lite_regs.v",
    "spw_axi_top.v",
)]


AXDZ = ROOT / "third_party" / "axidmaZero"
AXDZ_GEN = ROOT / "build" / "axidma"        # `build.py dma-headers`
DMA_SOURCES = AXIL_SOURCES + [RTL / "rmap_dma_adapt.v", RTL / "rmap_node_axil_dma.v"] + [
    AXDZ / "rtl" / f for f in (
        "axidmaz_fifo.v",
        "axidmaz_lite_mem.v",
        "axidmaz_lite_chan.v",
        "axidmaz_lite_tx.v",
        "axidmaz_lite_rx.v",
        "axidmaz_lite_core.v",
    )]


def run_bench(name, toplevel, test_module, sources, parameters=None, extra_env=None,
              includes=()):
    sim = os.environ.get("SIM", "icarus")
    runner = get_runner(sim)
    build_dir = ROOT / "sim_build" / (name if sim == "icarus" else f"{sim}_{name}")
    if sim == "icarus":
        # All sources are Verilog-2001; the runner's default is -g2012, where
        # identifiers such as `do` (used by spacewire_reloaded) are keywords.
        build_args = ["-g2001"]
    elif sim == "verilator":
        build_args = ["--coverage", "-Wno-fatal", str(TESTS / "coverage.vlt")]
        # Verilog-2001 for the same reason. Not with axidmaZero, whose
        # parameter checks use elaboration-time $error (later than 2001).
        if not any(AXDZ in Path(s).parents for s in sources):
            build_args.append("+1364-2001ext+v")
    else:
        build_args = []
    runner.build(
        sources=sources,
        includes=list(includes),
        hdl_toplevel=toplevel,
        build_dir=build_dir,
        parameters=parameters or {},
        build_args=build_args,
        timescale=("1ns", "1ps"),
        always=True,
    )
    results = runner.test(
        hdl_toplevel=toplevel,
        test_module=test_module,
        build_dir=build_dir,
        test_dir=TESTS,
        parameters=parameters or {},
        extra_env={"PYTHONPATH": str(TESTS),
                   "RMAP_PARAMS": json.dumps(parameters or {}),
                   **(extra_env or {})},
        results_xml=str(build_dir / "results.xml"),
        plusargs=[f"+verilator+coverage+file+{build_dir / 'coverage.dat'}"]
        if sim == "verilator" else [],
    )
    num_tests, num_failed = get_results(results)
    assert num_tests > 0, f"{name}: no tests ran"
    assert num_failed == 0, f"{name}: {num_failed} of {num_tests} tests failed"


def test_crc8():
    run_bench("crc8", "rmap_crc8", "cocotb_rmap_crc8", [RTL / "rmap_crc8.v"])


@pytest.mark.parametrize("params", [
    {"VERIFY_BYTES": 8},
    {"VERIFY_BYTES": 16, "ADDR_WIDTH": 40},
    {"VERIFY_BYTES": 8, "MEM_BURST": 16},
    {"VERIFY_BYTES": 16, "ADDR_WIDTH": 40, "MEM_BURST": 2},
    {"VERIFY_BYTES": 8, "MEM_BURST": 256},
], ids=["vb8", "vb16_a40", "burst16", "burst2_a40", "burst256"])
def test_target(params):
    name = f"target_vb{params['VERIFY_BYTES']}" + ("_a40" if "ADDR_WIDTH" in params else "")
    name += f"_burst{params['MEM_BURST']}" if "MEM_BURST" in params else ""
    run_bench(name, "rmap_target", "cocotb_rmap_target", TARGET_SOURCES, params)


def test_initiator():
    run_bench("initiator", "rmap_initiator", "cocotb_rmap_initiator",
              [RTL / "rmap_crc8.v", RTL / "rmap_initiator.v"])


def test_node():
    run_bench("node", "rmap_node", "cocotb_rmap_node", RMAP_SOURCES)


def test_node_burst():
    run_bench("node_burst", "rmap_node", "cocotb_rmap_node", RMAP_SOURCES, {"MEM_BURST": 4})


def test_interop_corpus_current():
    """tests/interop/gen740_corpus.json was generated from the committed
    generator, shim and gen740 submodule (`python build.py interop`)."""
    sys.path.insert(0, str(TESTS / "interop"))
    import gen_corpus
    corpus = json.loads(gen_corpus.CORPUS.read_text())
    gitlink = subprocess.run(["git", "ls-files", "-s", "third_party/gen740_spw_rmap"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    commit = gitlink[1] if gitlink else ""
    assert corpus["gen740_commit"] == commit, "gen740 submodule moved: run `build.py interop`"
    assert corpus["inputs_sha256"] == gen_corpus.inputs_digest(commit), \
        "corpus stale: run `python build.py interop`"
    assert len(corpus["target"]) == gen_corpus.TARGET_CASES
    assert len(corpus["initiator"]) == gen_corpus.INITIATOR_CASES


@pytest.mark.parametrize("burst", [1, 16], ids=["axil", "burst16"])
def test_interop(burst):
    cfg = json.loads((TESTS / "interop" / "gen740_corpus.json").read_text())["config"]
    run_bench("interop" + ("_burst" if burst > 1 else ""), "rmap_node", "cocotb_rmap_interop", RMAP_SOURCES,
              {"ADDR_WIDTH": cfg["addr_width"], "VERIFY_BYTES": cfg["verify_bytes"],
               "MEM_BURST": burst})


@pytest.fixture(scope="session")
def openrmap_netlist():
    """omap_core as a Verilog netlist (GHDL); a missing GHDL fails the
    bench rather than skipping it."""
    sys.path.insert(0, str(TESTS / "interop"))
    import openrmap_netlist as on
    try:
        return on.build()
    except RuntimeError as e:
        pytest.fail(str(e))


def test_openrmap_pins():
    """third_party/open_logic_ft is the Open Logic commit OpenRMAP pins."""
    nested = subprocess.run(["git", "-C", "third_party/openrmap", "ls-tree", "HEAD", "open-logic"],
                            cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    ours = subprocess.run(["git", "ls-files", "-s", "third_party/open_logic_ft"],
                          cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert nested and ours and nested[2] == ours[1], (nested, ours)


@pytest.mark.parametrize("burst", [1, 16], ids=["axil", "burst16"])
def test_openrmap(openrmap_netlist, burst):
    run_bench("openrmap" + ("_burst" if burst > 1 else ""), "rmap_openrmap_tb", "cocotb_rmap_openrmap",
              [ROOT / "tb" / "rmap_openrmap_tb.v", *RMAP_SOURCES, openrmap_netlist],
              {"MEM_BURST": burst})


@pytest.mark.parametrize("params", [
    {},
    {"PIO_DEPTH_LOG2": 2, "MAX_PATH": 31, "VERIFY_BYTES": 16, "ADDR_WIDTH": 40},
], ids=["default", "small_fifo"])
def test_node_axil(params):
    name = "node_axil" + ("_small" if params else "")
    run_bench(name, "rmap_node_axil", "cocotb_rmap_node_axil", AXIL_SOURCES, params)


def test_node_axil_ext():
    run_bench("node_axil_ext", "rmap_node_axil", "cocotb_rmap_node_axil_ext",
              AXIL_SOURCES, {"PIO_ENABLE": 0})


def test_dma_adapt():
    run_bench("dma_adapt", "rmap_dma_adapt", "cocotb_rmap_dma_adapt", [RTL / "rmap_dma_adapt.v"])


def test_spw_pair():
    spw_top = SPW / "spw_axi_top.v"
    if not spw_top.exists():
        pytest.fail("spacewire_reloaded submodule missing: run "
                    "`git submodule update --init`")
    run_bench("spw_pair", "rmap_spw_pair_tb", "cocotb_rmap_spw_pair",
              AXIL_SOURCES + SPW_SOURCES + [ROOT / "tb" / "rmap_spw_pair_tb.v"])


def build_driver(name, extra=()):
    """sw/rmap_node.c + tests/cosim_shim.c as a shared library for the
    co-simulation, built with $CC (else gcc, cc or clang on PATH). It is
    loaded into the Python running cocotb, so the compiler must target the
    same platform (on Windows: a 64-bit MinGW-w64 gcc, e.g. Vitis's)."""
    cc = os.environ.get("CC") or next(
        (c for c in ("gcc", "cc", "clang") if shutil.which(c)), None)
    if cc is None:
        pytest.fail("no C compiler for the driver co-simulation: put gcc on PATH or set CC")
    out_dir = ROOT / "sim_build" / name
    out_dir.mkdir(parents=True, exist_ok=True)
    lib = out_dir / (f"rmap_{name}" + (".dll" if os.name == "nt" else ".so"))
    cmd = [cc, "-shared", "-O1", "-g", "-std=c99", "-Wall", "-Wextra", "-Werror",
           f"-I{SW}", f"-I{TESTS}", "-DRMAP_NODE_PORT_HEADER=<cosim_port.h>",
           str(SW / "rmap_node.c"), str(TESTS / "cosim_shim.c"), *map(str, extra), "-o", str(lib)]
    cmd += ["-static-libgcc"] if os.name == "nt" else ["-fPIC"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        pytest.fail(f"driver library build failed ({' '.join(cmd)}):\n"
                    f"{result.stdout}{result.stderr}")
    return lib


@pytest.fixture(scope="session")
def driver_lib():
    return build_driver("driver")


@pytest.fixture(scope="session")
def dma_headers():
    """axidmaZero's generated headers in build/axidma."""
    result = subprocess.run([sys.executable, str(ROOT / "build.py"), "dma-headers"], cwd=ROOT,
                            capture_output=True, text=True)
    if result.returncode != 0:
        pytest.fail(f"axidmaZero headers failed:\n{result.stdout}{result.stderr}")
    return AXDZ_GEN


@pytest.fixture(scope="session")
def dma_driver_lib(dma_headers):
    """The driver library with sw/rmap_dma.c and axidmaZero's Lite driver."""
    baremetal = AXDZ / "sw" / "baremetal"
    return build_driver("dma_driver", [
        f"-I{baremetal / 'include'}", f"-I{dma_headers}",
        "-DAXDZ_PLATFORM_HEADER=<cosim_dma_port.h>", SW / "rmap_dma.c",
        TESTS / "cosim_dma_shim.c", baremetal / "src" / "axidmazero_lite.c"])


@pytest.mark.parametrize("params", [
    {},
    {"DMA_MAX_LEN": 256, "DMA_MAX_BURST": 4, "DMA_OUTSTANDING": 2, "ADDR_WIDTH": 40,
     "MEM_BURST": 8},
], ids=["default", "small"])
def test_dma_node(dma_driver_lib, dma_headers, params):
    run_bench("dma_node" + ("_small" if params else ""), "rmap_node_axil_dma",
              "cocotb_rmap_node_axil_dma", DMA_SOURCES, params,
              {"DRIVER_LIB": str(dma_driver_lib)}, includes=[dma_headers, AXDZ / "rtl"])


@pytest.mark.parametrize("params", [
    {},
    {"PIO_DEPTH_LOG2": 2, "MAX_PATH": 31},
    {"PIO_ENABLE": 0},
], ids=["default", "small_fifo", "ext"])
def test_driver(driver_lib, params):
    name = "driver" + {"": "", "PIO_DEPTH_LOG2": "_small", "PIO_ENABLE": "_ext"}[
        next(iter(params), "")]
    run_bench(name, "rmap_node_axil", "cocotb_rmap_driver", AXIL_SOURCES, params,
              {"DRIVER_LIB": str(driver_lib)})


@pytest.fixture(scope="session")
def board_fw():
    """The Arty A7 board firmware (build/fw/fw.mem), built by `build.py fw`
    with a RISC-V gcc ($RISCV_PREFIX or on PATH; on Windows, WSL's)."""
    result = subprocess.run([sys.executable, str(ROOT / "build.py"), "fw"], cwd=ROOT,
                            capture_output=True, text=True)
    if result.returncode != 0:
        pytest.fail(f"board firmware build failed:\n{result.stdout}{result.stderr}")
    return ROOT / "build" / "fw" / "fw.mem"


def test_board(dma_driver_lib, board_fw):
    sys.path.insert(0, str(ROOT / "fpga" / "arty_a7"))
    import board
    board.require_fcapz()
    run_bench("board", "rmap_board_sys", "cocotb_rmap_board", board.SYS_RTL,
              {"FW_MEM": f'"{board_fw.as_posix()}"', "UART_BAUD": 12_500_000},
              {"DRIVER_LIB": str(dma_driver_lib)}, includes=board.DMA_INCLUDES)
