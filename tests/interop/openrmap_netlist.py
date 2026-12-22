# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Verilog netlist of OpenRMAP's omap_core for the interoperability bench.

OpenRMAP (third_party/openrmap) is an RMAP target and initiator in VHDL-2008,
written independently of this repository, on the Open Logic library
(third_party/open_logic_ft). Icarus does not simulate VHDL, so GHDL
synthesises omap_core to a Verilog netlist (`ghdl synth --out=verilog`),
which tb/rmap_openrmap_tb.v instantiates next to rmap_node. The netlist is
generated into sim_build/openrmap_netlist/ and never committed; it is rebuilt when
a submodule, a generic, GHDL or this file changes.

GHDL is $GHDL, else `ghdl` on PATH (4.1 or later).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OPENRMAP = ROOT / "third_party" / "openrmap"
OLO = ROOT / "third_party" / "open_logic_ft"
OUT = ROOT / "sim_build" / "openrmap_netlist"

# omap_core generics (integers only: GHDL's -g takes them as given).
# AxiAddrWidth_g 32, as rmap_node in the bench (omap_core rejects address
# bits above it, and the Annex A.4 examples use 0xA0000000); the bench's
# memory decodes the low 16 bits. The reply timeout is Timeout_g ticks of
# TickCycles_g + 1 clocks (100 x 100 cycles).
GENERICS = {
    "AxiAddrWidth_g": 32,
    "TickCycles_g": 99,
    "Timeout_g": 100,
}


def ghdl() -> str | None:
    return os.environ.get("GHDL") or shutil.which("ghdl")


def gitlink(path: Path) -> str:
    out = subprocess.run(["git", "ls-files", "-s", path.relative_to(ROOT).as_posix()],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return out[1] if out else ""


def _sources() -> tuple[list[Path], list[Path]]:
    """Open Logic files (all but the fixed-point, interface and third-party
    ones, which omap_core does not use) and OpenRMAP files, in compile order."""
    olo = [OLO / f for f in (OLO / "compile_order.txt").read_text().split()
           if not any(s in f for s in ("/fix/", "/intf/", "3rdParty"))]
    omap = [OPENRMAP / f for f in (OPENRMAP / "compile_order.txt").read_text().split()]
    return olo, omap


def digest(tool: str) -> str:
    version = subprocess.run([tool, "--version"], capture_output=True, text=True).stdout
    h = hashlib.sha256()
    for part in (gitlink(OPENRMAP), gitlink(OLO), repr(sorted(GENERICS.items())),
                 version.splitlines()[0] if version else ""):
        h.update(part.encode() + b"\0")
    h.update(Path(__file__).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def build() -> Path:
    """Return the netlist, (re)generating it if needed. Raises RuntimeError
    with the reason when it cannot."""
    tool = ghdl()
    if tool is None:
        raise RuntimeError("GHDL not found: put ghdl on PATH or set GHDL")
    if not (OPENRMAP / "compile_order.txt").exists() or \
            not (OLO / "compile_order.txt").exists():
        raise RuntimeError("third_party/openrmap or third_party/open_logic_ft is missing: "
                           "run `git submodule update --init`")
    netlist, stamp = OUT / "omap_core.v", OUT / "omap_core.sha256"
    key = digest(tool)
    if netlist.exists() and stamp.exists() and stamp.read_text() == key:
        return netlist
    work = OUT / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    common = ["--std=08", f"--workdir={work}", f"-P{work}", "-frelaxed"]

    def run(args: list[str]) -> str:
        r = subprocess.run([tool, *args], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"ghdl {' '.join(args)} failed:\n{r.stdout}{r.stderr}")
        return r.stdout

    olo, omap = _sources()
    for f in olo:
        run(["-a", *common, "--work=olo", str(f)])
    for f in omap:
        run(["-a", *common, "--work=work", str(f)])
    text = run(["synth", *common, "--work=work",
                *(f"-g{k}={v}" for k, v in GENERICS.items()), "--out=verilog", "omap_core"])
    netlist.write_text(text)
    stamp.write_text(key)
    return netlist
