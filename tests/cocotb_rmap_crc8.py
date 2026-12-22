# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb test for rtl/rmap_crc8.v: exhaustive against the Python model."""

import cocotb
from cocotb.triggers import Timer

import rmap_model as rm


@cocotb.test()
async def crc8_exhaustive(dut):
    """All 65536 (crc_in, data) pairs, plus the published table head."""
    assert [rm.crc8([i]) for i in range(16)] == rm.CRC_TABLE_HEAD
    for crc_in in range(256):
        for data in range(256):
            dut.crc_in.value = crc_in
            dut.data.value = data
            await Timer(1, unit="ns")
            got = int(dut.crc_out.value)
            exp = rm.crc8([data], crc_in)
            assert got == exp, f"crc_in={crc_in:#04x} data={data:#04x}: {got:#04x} != {exp:#04x}"
    for i, exp in enumerate(rm.CRC_TABLE_HEAD):
        dut.crc_in.value = 0
        dut.data.value = i
        await Timer(1, unit="ns")
        assert int(dut.crc_out.value) == exp
