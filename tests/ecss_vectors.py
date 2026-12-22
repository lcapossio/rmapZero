# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Literal test vectors transcribed from ECSS-E-ST-50-52C (5 February 2010).

These are independent of rmap_model.py: the byte strings are copied from the
standard, not generated, so the model and the RTL are both checked against
them.
"""

from __future__ import annotations

from dataclasses import dataclass

# Annex A.4 prerequisites.
A4_KEY = 0x00
A4_TLA = 0xFE
A4_MEM_BASE = 0xA0000000
A4_DATA0 = bytes.fromhex("0123456789ABCDEF1011121314151617")   # at +0x00
A4_DATA1 = bytes(range(0xA0, 0xB0))                              # at +0x10


@dataclass
class A4Pair:
    name: str
    target_path: bytes      # target SpaceWire address (not in the header CRC)
    command: bytes          # TLA .. end of command (header, data, data CRC)
    reply: bytes            # reply SpaceWire address + reply packet
    reply_path_len: int     # leading bytes of reply that are the reply path


A4_PAIRS = [
    A4Pair(
        "write with reply, no SpaceWire addresses",
        b"",
        bytes.fromhex("FE 01 6C 00 67 00 00 00 A0 00 00 00 00 00 10 9F")
        + A4_DATA0 + bytes([0x56]),
        bytes.fromhex("67 01 2C 00 FE 00 00 ED"),
        0),
    A4Pair(
        "incrementing read, no SpaceWire addresses",
        b"",
        bytes.fromhex("FE 01 4C 00 67 00 01 00 A0 00 00 00 00 00 10 C9"),
        bytes.fromhex("67 01 0C 00 FE 00 01 00 00 00 10 6D")
        + A4_DATA0 + bytes([0x56]),
        0),
    A4Pair(
        "write with reply, with SpaceWire addresses",
        bytes.fromhex("11 22 33 44 55 66 77"),
        bytes.fromhex("FE 01 6E 00 00 99 AA BB CC DD EE 00"
                      "67 00 02 00 A0 00 00 10 00 00 10 7F")
        + A4_DATA1 + bytes([0xB4]),
        bytes.fromhex("99 AA BB CC DD EE 00 67 01 2E 00 FE 00 02 1D"),
        7),
    A4Pair(
        "incrementing read, with SpaceWire addresses",
        bytes.fromhex("11 22 33 44"),
        bytes.fromhex("FE 01 4D 00 99 AA BB CC 67 00 03 00 A0 00 00 10"
                      "00 00 10 F7"),
        bytes.fromhex("99 AA BB CC 67 01 0D 00 FE 00 03 00 00 00 10 52")
        + A4_DATA1 + bytes([0xB4]),
        4),
]

# Table 5-3: Reply Address field -> Reply SpaceWire Address.
TABLE_5_3 = [
    ("00 00 00 00", "00"),
    ("00 00 01 02", "01 02"),
    ("00 01 00 02", "01 00 02"),
    ("00 01 02 00", "01 02 00"),
    ("00 00 00 01 02 03 04 05", "01 02 03 04 05"),
    ("00 00 66 05", "66 05"),
    ("00 54 08 00", "54 08 00"),
]
