# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Simulator-free checks of the Python RMAP reference model."""

import ecss_vectors as ev
import rmap_model as rm


def test_crc_matches_standard_table_head():
    assert [rm.crc8([i]) for i in range(16)] == rm.CRC_TABLE_HEAD


def test_crc_residue_is_zero():
    data = bytes(range(37))
    assert rm.crc8(data + bytes([rm.crc8(data)])) == 0


def test_command_header_layout():
    c = rm.Command(code=rm.CMD_WRITE | rm.FLAG_REPLY | rm.FLAG_INC, tla=0xFE,
                   key=0x20, ila=0x67, tid=0x1234, ext=0x01, addr=0xA0B0C0D0,
                   length=3, data=b"\x01\x02\x03", reply_addr=b"\x05")
    h = c.header()
    assert len(h) == 16 + 4
    assert h[:4] == bytes([0xFE, 0x01, 0x6D, 0x20])        # instr 01 1011 01
    assert h[4:8] == b"\x00\x00\x00\x05"
    assert h[8:12] == bytes([0x67, 0x12, 0x34, 0x01])
    assert h[12:19] == bytes([0xA0, 0xB0, 0xC0, 0xD0, 0, 0, 3])
    assert rm.crc8(h) == 0


def test_reply_address_stripping():
    # ECSS-E-ST-50-52C Table 5-3, plus the empty field.
    for field, path in ev.TABLE_5_3:
        assert rm.strip_reply_address(bytes.fromhex(field)) == bytes.fromhex(path)
    assert rm.strip_reply_address(bytes(8)) == b"\x00"
    assert rm.strip_reply_address(b"") == b""


def test_annex_a4_vectors():
    """The model encodes the Annex A.4 commands and answers with its replies."""
    mem = rm.Memory()
    model = rm.TargetModel(rm.TargetConfig(tla=ev.A4_TLA, key=ev.A4_KEY), mem)
    for pair in ev.A4_PAIRS:
        cmd = rm.parse_command(pair.command, pair.target_path)
        assert cmd.build() == pair.target_path + pair.command, pair.name
        res = model.execute(pair.command)
        assert res.status == rm.ST_OK and res.reply == pair.reply, pair.name


def test_model_write_read_roundtrip():
    mem = rm.Memory()
    t = rm.TargetModel(rm.TargetConfig(), mem)
    w = rm.Command(code=0b1011, addr=0x102, length=5, data=b"abcde")
    r = t.execute(w.build())
    assert r.status == rm.ST_OK and rm.parse_reply(r.reply).status == 0
    rd = rm.Command(code=rm.CMD_READ_INC, addr=0x102, length=5)
    r = t.execute(rd.build())
    assert rm.parse_reply(r.reply).data == b"abcde"
