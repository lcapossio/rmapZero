# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""sw/regmap.py against the RTL, the specification and the generated header.

The cocotb benches take their register constants from sw/regmap.py, so the
field layouts are exercised there; these checks pin the offsets, the error
bit indices, the ID/version values and the committed C header.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw"))
import regmap  # noqa: E402

RTL = (ROOT / "rtl" / "rmap_axil_regs.v").read_text(encoding="utf-8")
SPEC = (ROOT / "docs" / "rmap_spec.md").read_text(encoding="utf-8")


def rtl_localparams():
    return {m.group(1): int(m.group(2), 16) for m in re.finditer(
        r"localparam\s+\[\d+:0\]\s+(\w+)\s*=\s*\d+'h([0-9A-Fa-f]+)\s*;", RTL)}


def test_header_up_to_date():
    committed = (ROOT / regmap.HEADER_PATH).read_bytes().decode("utf-8")
    assert committed == regmap.render_header(), \
        f"{regmap.HEADER_PATH} is stale: run `python build.py regs`"


def test_offsets_match_rtl():
    lp = rtl_localparams()
    assert lp["CORE_ID"] == regmap.CORE_ID and lp["VERSION"] == regmap.VERSION
    words = {k: v for k, v in lp.items() if k.startswith("R_")}
    named = {r.rtl: r for r in regmap.REGS if r.rtl}
    assert set(words) == set(named), set(words) ^ set(named)
    for name, word in words.items():
        assert 4 * word == named[name].offset, (name, 4 * word, named[name].offset)
    # Counters: consecutive words from R_CNT0.
    counters = [r for r in regmap.REGS if r.name.endswith("_COUNT")]
    for k, r in enumerate(counters):
        assert r.offset == 4 * words["R_CNT0"] + 4 * k, r.name
    # No overlaps, all inside the aperture, word aligned.
    offs = sorted(regmap.offsets().values())
    assert len(offs) == len(set(offs)) and offs[-1] < regmap.APERTURE
    assert all(o % 4 == 0 for o in offs)


def test_error_bits_match_rtl():
    ebits = {m.group(1): int(m.group(2)) for m in re.finditer(
        r"localparam\s+integer\s+E_(\w+)\s*=\s*(\d+)\s*;", RTL)}
    fields = {f.name: f.lsb for f in regmap.regs_by_name()["CSR_ERROR"].fields}
    assert ebits == fields


def test_fields_well_formed():
    for r in regmap.REGS:
        used = 0
        for f in r.fields:
            assert 0 <= f.lsb and f.lsb + f.width <= 32, (r.name, f.name)
            assert not used & f.mask, f"{r.name}.{f.name} overlaps"
            used |= f.mask


def test_spec_register_table():
    rows = {}
    for m in re.finditer(r"^\| (0x[0-9A-F]{2})(?:–(0x[0-9A-F]{2}))? \| ([A-Z0-9_]+)(?:\.\.\d+)? \| "
                         r"([A-Z0-9 /]+) \|", SPEC, re.M):
        rows[m.group(3)] = (int(m.group(1), 16), m.group(2), m.group(4).strip())
    for r in regmap.REGS:
        key = r.name if r.count == 1 else f"{r.name}0"
        assert key in rows, f"{key} missing from the spec register table"
        off, last, access = rows[key]
        assert off == r.offset, (key, off, r.offset)
        if r.count > 1:
            assert int(last, 16) == r.offset + 4 * (r.count - 1), key
        want = "W1C / RO" if r.name == "IRQ_STATUS" else r.access
        assert access == want, (key, access, want)
    assert len(rows) == len(regmap.REGS), sorted(set(rows) - {
        r.name if r.count == 1 else f"{r.name}0" for r in regmap.REGS})
    assert f"`0x{regmap.CORE_ID:08X}`" in SPEC and f"`0x{regmap.VERSION:08X}`" in SPEC
