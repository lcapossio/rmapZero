# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb regression for rtl/rmap_initiator.v.

The far end is either the Python TargetModel (randomised end-to-end checks)
or hand-built reply packets (matching, timeout and corruption cases).
"""

from __future__ import annotations

import dataclasses
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

import ecss_vectors as ev
import rmap_model as rm
from rmap_model import EEP, EOP, Command, Memory, TargetConfig, TargetModel
from sim_models import InitiatorDriver, NCharSink, NCharSource, heartbeat

MAX_PATH = 8
ERR_TIMEOUT, ERR_DCRC, ERR_TRUNC, ERR_LONG = 1, 2, 4, 8
T_HDR, T_DATA, T_EOP = 2, 3, 5             # rmap_initiator tstate
R_DATA, R_PAD, R_DCRC, R_EOP = 2, 3, 4, 5   # rmap_initiator rstate


class Env:
    def __init__(self, dut, idle_prob=0.0, ready_prob=1.0, seed=1):
        self.dut = dut
        self.clk = dut.clk
        self.cmd_sink = NCharSink(dut, "m_axis", self.clk, ready_prob, seed)
        self.rep_src = NCharSource(dut, "s_axis", self.clk, idle_prob, seed + 1)
        self.ini = InitiatorDriver(dut, self.clk, "", idle_prob, ready_prob, seed + 2)
        self.unexpected = 0
        self.causes = []                # stat_unexpected_cause, one per drop

    async def start(self, timeout=0):
        dut = self.dut
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(dut, 500.0, "rmap_initiator"))
        dut.cfg_timeout.value = timeout
        dut.rst.value = 1
        await ClockCycles(self.clk, 5)
        dut.rst.value = 0
        cocotb.start_soon(self._stat_monitor())
        await ClockCycles(self.clk, 2)

    async def _stat_monitor(self):
        while True:
            await RisingEdge(self.clk)
            if self.dut.stat_unexpected.value == 1:
                self.unexpected += 1
                self.causes.append(int(self.dut.stat_unexpected_cause.value))

    async def issue(self, c: Command):
        await self.ini.issue(c)

    async def response(self, timeout=200000):
        return await self.ini.response(timeout)

    async def rd_data(self, timeout=2000):
        return await self.ini.rd_data(timeout)


def cmd(code, **kw):
    return Command(code=code, **kw)


async def wait_state(clk, sig, value, what, timeout=10000):
    """Wait (sampling at falling edges) until FSM state sig equals value."""
    for _ in range(timeout):
        await FallingEdge(clk)
        if int(sig.value) == value:
            return
    raise AssertionError(f"timeout waiting for {what}")


WR, V, R, I = rm.CMD_WRITE, rm.FLAG_VERIFY, rm.FLAG_REPLY, rm.FLAG_INC


@cocotb.test()
async def command_encoding(dut):
    """Transmitted command bytes equal the model for many command forms."""
    env = Env(dut)
    await env.start()
    cases = [
        cmd(rm.CMD_READ_INC, addr=0x12345678, length=16, tid=1),
        cmd(rm.CMD_READ_SINGLE, addr=0x4, length=4, tid=2, ext=0xA5, key=0x77),
        cmd(WR | I, addr=0x100, length=5, data=b"\x01\x02\x03\x04\x05", tid=3),
        cmd(WR | V | R | I, addr=0x101, length=3, data=b"abc", tid=4,
            reply_addr=b"\x03\x04", path=b"\x01\x02"),
        cmd(rm.CMD_RMW_INC, addr=0x200, length=4, data=b"\x11\x22\xF0\x0F", tid=5,
            reply_addr=bytes(range(1, 13)), path=bytes(range(10, 18))),
        cmd(WR, addr=0x300, length=0, tid=6, path=b"\x05"),
        cmd(0b0000, addr=0x300, length=7, tid=7),
    ]
    for c in cases:
        await env.issue(c)
        body, end = await env.cmd_sink.recv()
        assert end == EOP
        assert body == c.build(), f"tid {c.tid}:\n got {body.hex()}\n exp {c.build().hex()}"
        if c.code & R:
            # Answer replies so the initiator completes.
            data = bytes(c.length // 2 if c.code == rm.CMD_RMW_INC else c.length) \
                if not (c.code & WR) else b""
            env.rep_src.send(rm.build_reply(c, 0, data, with_path=False))
            if data:
                assert await env.rd_data() == data
        st, err, tid, ln = await env.response()
        assert (st, err, tid) == (0, 0, c.tid), (st, err, tid)


@cocotb.test()
async def ecss_annex_a4_vectors(dut):
    """The Annex A.4 commands are sent byte-exact and their replies (as
    delivered after the routers stripped the reply address) complete them."""
    env = Env(dut)
    await env.start()
    for pair in ev.A4_PAIRS:
        c = rm.parse_command(pair.command, pair.target_path)
        await env.issue(c)
        body, end = await env.cmd_sink.recv()
        assert (body, end) == (pair.target_path + pair.command, EOP), pair.name
        delivered = pair.reply[pair.reply_path_len:]
        env.rep_src.send(delivered, EOP)
        rep = rm.parse_reply(delivered)
        if rep.data:
            assert await env.rd_data() == rep.data, pair.name
        st, err, tid, ln = await env.response()
        assert (st, err, tid, ln) == (0, 0, c.tid, len(rep.data)), pair.name


async def model_responder(env, model):
    """Answer every command packet with the Python target model."""
    while True:
        body, end = await env.cmd_sink.recv(timeout_cycles=10**9)
        res = model.execute(body, end)
        if res.reply is not None:
            env.rep_src.send(res.reply, EEP if res.reply_eep else EOP)


@cocotb.test()
async def end_to_end_with_model_target(dut):
    """Random commands against the model target, with back-pressure."""
    env = Env(dut, idle_prob=0.3, ready_prob=0.5, seed=5)
    await env.start(timeout=20000)
    mem = Memory()
    model = TargetModel(TargetConfig(tla=0xFE, key=0x00), mem)
    shadow = Memory()
    cocotb.start_soon(model_responder(env, model))
    rng = random.Random(99)
    for n in range(250):
        code = rng.choice([rm.CMD_READ_INC, rm.CMD_READ_SINGLE, rm.CMD_RMW_INC,
                           WR | R | I, WR | I, WR | V | R | I, WR | R])
        length = rng.choice([0, 2, 4, 6, 8]) if code == rm.CMD_RMW_INC else \
            rng.choice([0, 1, 3, 4, 8]) if code & V else rng.choice([0, 1, 2, 5, 12, 33])
        data = bytes(rng.randrange(256) for _ in range(length))
        c = cmd(code, addr=0x1000 + rng.randrange(64), length=length, data=data,
                tid=n, ila=rng.randrange(256))
        await env.issue(c)
        # Expected result from a shadow copy of the model.
        exp = TargetModel(TargetConfig(tla=0xFE, key=0x00), shadow).execute(c.build())
        st, err, tid, ln = await env.response()
        assert tid == n and err == 0, (n, st, err)
        assert st == exp.status
        if exp.reply is not None and not (code & WR):
            rep = rm.parse_reply(exp.reply)
            assert ln == len(rep.data)
            if rep.data:
                assert await env.rd_data() == rep.data, f"#{n} read data"
        else:
            assert ln == 0
    assert mem.data == shadow.data
    assert env.unexpected == 0


@cocotb.test()
async def reply_matching_and_errors(dut):
    """Unexpected packets are dropped; reply corruption is reported."""
    env = Env(dut)
    await env.start(timeout=3000)
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x1234, ila=0x22)
    good = rm.build_reply(rd, 0, b"\xA1\xB2\xC3\xD4")

    async def run(c, replies, exp_status, exp_err, exp_data=None, exp_unexp=0, exp_causes=None):
        u0 = env.unexpected
        c0 = len(env.causes)
        await env.issue(c)
        await env.cmd_sink.recv()
        for body, end in replies:
            env.rep_src.send(body, end)
        st, err, tid, ln = await env.response()
        assert (st, err, tid) == (exp_status, exp_err, c.tid), (st, err, tid)
        if exp_data is not None:
            assert ln == len(exp_data)
            if exp_data:
                assert await env.rd_data() == exp_data
        await env.rep_src.wait_idle()
        await ClockCycles(env.clk, 20)
        assert env.unexpected - u0 == exp_unexp, (env.unexpected - u0, exp_unexp)
        if exp_causes is not None:
            assert env.causes[c0:] == exp_causes, (env.causes[c0:], exp_causes)

    other_tid = rm.build_reply(cmd(rm.CMD_READ_INC, length=4, tid=0x1235, ila=0x22), 0, bytes(4))
    other_ila = rm.build_reply(cmd(rm.CMD_READ_INC, length=4, tid=0x1234, ila=0x23), 0, bytes(4))
    other_tla = rm.build_reply(cmd(rm.CMD_READ_INC, length=4, tid=0x1234, ila=0x22, tla=0x10), 0, bytes(4))
    other_ins = rm.build_reply(cmd(rm.CMD_READ_SINGLE, length=4, tid=0x1234, ila=0x22), 0, bytes(4))
    bad_hcrc = good[:11] + bytes([good[11] ^ 1]) + good[12:]
    command = rd.build()
    # Reserved packet type (instruction bits 7:6 = 10 / 11), header CRC good.
    resv_type = [hdr_fix(good, 2, good[2] | t << 6) for t in (0b10, 0b11)]
    await run(rd, [(other_tid, EOP), (other_ila, EOP),
                   (other_ins, EOP), (bad_hcrc, EOP), (command, EOP),
                   (b"\x22\x02\x0C", EOP), (good[:5], EOP), (good[:9], EEP),
                   (resv_type[0], EOP), (resv_type[1], EOP),
                   # Extended (5.2.3b) and reserved (5.2.2c) protocol ids.
                   (b"\x22\x00\x01\x00" + good[2:], EOP), (b"\x22\xFF" + good[2:], EOP),
                   (good, EOP)],
              0, 0, b"\xA1\xB2\xC3\xD4", exp_unexp=12,
              exp_causes=[rm.INI_DROP_UNMATCHED] * 3 +
              [rm.INI_DROP_HDR_CRC, rm.INI_DROP_COMMAND, rm.INI_DROP_PROTOCOL,
               rm.INI_DROP_HDR_EOP, rm.INI_DROP_HDR_EEP] + [rm.INI_DROP_INVALID] * 2 +
              [rm.INI_DROP_PROTOCOL] * 2)
    # Read reply with the reserved header byte not zero (5.4.3.11): an
    # invalid reply, discarded even though both CRCs are good. The command
    # then times out.
    resv = hdr_fix(good, 7, 0x01)
    assert resv.hex() == "22010c00fe1234010000049ea1b2c3d4d6", resv.hex()
    await run(rd, [(resv, EOP)], 0, ERR_TIMEOUT, b"", exp_unexp=1,
              exp_causes=[rm.INI_DROP_INVALID])
    # The same for an RMW reply (5.5.3.12).
    rmw = cmd(rm.CMD_RMW_INC, addr=0x40, length=4, data=b"\x01\x02\xFF\xFF", tid=0x1236,
              ila=0x22)
    rmw_good = rm.build_reply(rmw, 0, b"\x5A\xA5")
    await run(rmw, [(hdr_fix(rmw_good, 7, 0x80), EOP)], 0, ERR_TIMEOUT, b"", exp_unexp=1,
              exp_causes=[rm.INI_DROP_INVALID])
    # RMW reply data errors are flagged like read replies.
    await run(rmw, [(rmw_good[:-1] + bytes([rmw_good[-1] ^ 1]), EOP)], 0, ERR_DCRC,
              b"\x5A\xA5")
    await run(rmw, [(rmw_good[:13], EOP)], 0, ERR_TRUNC, b"\x5A\x00")
    await run(rmw, [(rmw_good, EOP)], 0, 0, b"\x5A\xA5")
    # A reply carrying the target's own logical address still matches (5.3.2.7).
    await run(rd, [(other_tla, EOP)], 0, 0, bytes(4))
    # Corrupted data CRC: data still delivered, error flagged.
    await run(rd, [(good[:-1] + bytes([good[-1] ^ 0x40]), EOP)], 0, ERR_DCRC,
              b"\xA1\xB2\xC3\xD4")
    # Truncated data: padded to the reply length.
    await run(rd, [(good[:14], EOP)], 0, ERR_TRUNC, b"\xA1\xB2\x00\x00")
    await run(rd, [(good[:13], EEP)], 0, ERR_TRUNC, b"\xA1\x00\x00\x00")
    # Missing EOP marker -> EEP after data CRC.
    await run(rd, [(good, EEP)], 0, ERR_TRUNC, b"\xA1\xB2\xC3\xD4")
    # Characters after the data CRC.
    await run(rd, [(good + b"\x00", EOP)], 0, ERR_LONG, b"\xA1\xB2\xC3\xD4")
    # Reply data length larger than requested: no data delivered.
    big = rm.build_reply(rd, 0, bytes(5))
    await run(rd, [(big, EOP)], 0, ERR_LONG, b"")
    # Error reply with zero length; without its data CRC byte it is
    # truncated (the byte is mandatory, ECSS 5.4.2.13).
    err_rep = rm.build_reply(rd, 3, b"")
    await run(rd, [(err_rep, EOP)], 3, 0, b"")
    await run(rd, [(err_rep[:-1], EOP)], 3, ERR_TRUNC, b"")
    # Write reply.
    wr = cmd(WR | R | I, addr=0x80, length=2, data=b"\x01\x02", tid=0x0042, ila=0x22)
    await run(wr, [(rm.build_reply(wr, 0), EOP)], 0, 0, b"")
    await run(wr, [(rm.build_reply(wr, 10), EOP)], 10, 0, b"")
    await run(wr, [(rm.build_reply(wr, 0), EEP)], 0, ERR_TRUNC, b"")
    # Timeout, then the late reply is discarded as unexpected.
    await run(rd, [], 0, ERR_TIMEOUT, b"")
    c0 = len(env.causes)
    env.rep_src.send(good, EOP)
    await env.rep_src.wait_idle()
    await ClockCycles(env.clk, 30)
    assert env.causes[c0:] == [rm.INI_DROP_UNMATCHED], env.causes[c0:]
    # Still works afterwards.
    await run(rd, [(good, EOP)], 0, 0, b"\xA1\xB2\xC3\xD4")


def hdr_fix(reply: bytes, idx: int, value: int) -> bytes:
    """Replace one reply header byte and recompute the header CRC."""
    hl = 8 if reply[2] & 0x20 else 12
    b = bytearray(reply)
    b[idx] = value
    b[hl - 1] = rm.crc8(b[:hl - 1])
    return bytes(b)


async def check_single_response(env, rsp_task, exp, rd_exp=None):
    """rsp_task (started before the reply) takes the response as soon as it
    is raised; check it, then check that no second response or stray read
    data follows."""
    got = await rsp_task
    assert got == exp, (got, exp)
    if rd_exp:
        assert await env.rd_data() == rd_exp
    await env.rep_src.wait_idle()
    await ClockCycles(env.clk, 20)
    assert env.dut.rsp_valid.value == 0, "second response for one command"
    assert env.ini.rd_queue.empty(), "stray m_rd data"


@cocotb.test()
async def timeout_boundary(dut):
    """Replies landing around the timeout expiry give exactly one response."""
    tmo = 120
    env = Env(dut)
    await env.start(timeout=tmo)
    data = b"\x5A\xA5\x01\x02"
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x0BAD, ila=0x22)
    good = rm.build_reply(rd, 0, data, with_path=False)
    outcomes = set()
    # Sweep the reply start across the expiry, so the header CRC lands on
    # every cycle around it (including the expiry cycle itself). Responses
    # are taken as soon as they are raised, so a second one would show.
    for delay in range(tmo - 30, tmo + 4):
        u0 = env.unexpected
        await env.issue(rd)
        await env.cmd_sink.recv()
        rsp = cocotb.start_soon(env.response())
        await ClockCycles(env.clk, delay)
        env.rep_src.send(good, EOP)
        st, err, tid, ln = await rsp
        if err == ERR_TIMEOUT:
            assert (st, tid, ln) == (0, rd.tid, 0), (delay, st, tid, ln)
            await env.rep_src.wait_idle()
            await ClockCycles(env.clk, 5)
            assert env.unexpected - u0 == 1, f"delay {delay}: late reply not discarded"
        else:
            assert (st, err, tid, ln) == (0, 0, rd.tid, 4), (delay, st, err, ln)
            assert await env.rd_data() == data
        outcomes.add(err)
        await env.rep_src.wait_idle()
        await ClockCycles(env.clk, 20)
        assert dut.rsp_valid.value == 0, f"delay {delay}: second response"
        assert env.ini.rd_queue.empty(), f"delay {delay}: stray m_rd data"
    assert outcomes == {0, ERR_TIMEOUT}, outcomes

    # Oversized matching reply still being drained when the timeout would
    # expire: a single "too long" response.
    big = rm.build_reply(rd, 0, bytes(3 * tmo))
    await env.issue(rd)
    await env.cmd_sink.recv()
    rsp = cocotb.start_soon(env.response())
    env.rep_src.send(big, EOP)
    await check_single_response(env, rsp, (0, ERR_LONG, rd.tid, 0))

    # Long reply whose data delivery is slower than the timeout.
    rd2 = cmd(rm.CMD_READ_INC, addr=0x40, length=2 * tmo, tid=0x0BAE, ila=0x22)
    payload = bytes(range(256))[:2 * tmo]
    await env.issue(rd2)
    await env.cmd_sink.recv()
    rsp = cocotb.start_soon(env.response())
    env.rep_src.send(rm.build_reply(rd2, 0, payload, with_path=False), EOP)
    await check_single_response(env, rsp, (0, 0, rd2.tid, len(payload)), payload)


@cocotb.test()
async def timeout_starts_after_eop_accepted(dut):
    """The timeout runs from the accepted command EOP, not from when it was
    queued behind a stalled output."""
    tmo = 40
    env = Env(dut)
    await env.start(timeout=tmo)
    data = b"\x10\x20"
    rd = cmd(rm.CMD_READ_INC, addr=0x80, length=2, tid=0x0777, ila=0x22)
    await env.issue(rd)
    # Stall the output once the EOP is about to be loaded (T_EOP).
    await wait_state(env.clk, dut.tstate, T_EOP, "tstate T_EOP")
    env.cmd_sink.ready_prob = 0.0
    for _ in range(3 * tmo):
        await RisingEdge(env.clk)
        assert dut.rsp_valid.value == 0, "timed out before the EOP was sent"
    assert dut.m_axis_tvalid.value == 1 and dut.m_axis_tlast.value == 1
    env.cmd_sink.ready_prob = 1.0
    await env.cmd_sink.recv()
    rsp = cocotb.start_soon(env.response())
    env.rep_src.send(rm.build_reply(rd, 0, data, with_path=False), EOP)
    await check_single_response(env, rsp, (0, 0, rd.tid, 2), data)


@cocotb.test()
async def no_reply_commands_complete_immediately(dut):
    """Write without reply completes after EOP; cmd_ready waits for rsp."""
    env = Env(dut)
    await env.start()
    for n in range(5):
        c = cmd(WR | I, addr=0x10 * n, length=3, data=bytes([n, n, n]), tid=n)
        await env.issue(c)
        body, _ = await env.cmd_sink.recv()
        assert body == c.build()
        st, err, tid, ln = await env.response()
        assert (st, err, tid, ln) == (0, 0, n, 0)
    # The response waits for the EOP to be accepted.
    c = cmd(WR | I, addr=0x80, length=1, data=b"\x01", tid=9)
    await env.issue(c)
    await wait_state(env.clk, dut.tstate, T_EOP, "tstate T_EOP")
    env.cmd_sink.ready_prob = 0.0
    dut.rsp_ready.value = 1
    for _ in range(50):
        await RisingEdge(env.clk)
        assert dut.rsp_valid.value == 0, "no-reply command completed before its EOP was taken"
    env.cmd_sink.ready_prob = 1.0
    assert (await env.cmd_sink.recv())[0] == c.build()
    assert await env.response() == (0, 0, 9, 0)


@cocotb.test()
async def abort_command_transmission(dut):
    """ABORT while a command is being sent: the packet ends with EEP (after
    any beat already presented), one aborted response, then normal use."""
    env = Env(dut)
    await env.start()
    # Write data starved in T_DATA.
    full = cmd(WR | R | I, addr=0x100, length=10, data=bytes(range(10)), tid=0x55)
    await env.issue(dataclasses.replace(full, data=full.data[:3]))
    await wait_state(env.clk, dut.tstate, T_DATA, "tstate T_DATA")
    await ClockCycles(env.clk, 30)
    assert int(dut.tstate.value) == T_DATA
    assert await env.ini.abort() == (0, 0, full.tid, 0) and env.ini.last_abort
    body, end = await env.cmd_sink.recv()
    assert (body, end) == (full.build()[:len(full.header()) + 3], EEP), body.hex()

    # Output stalled in the header: the held beat stays until accepted.
    c2 = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x56, path=b"\x01\x02")
    await env.issue(c2)
    await wait_state(env.clk, dut.tstate, T_HDR, "tstate T_HDR")
    env.cmd_sink.ready_prob = 0.0
    await ClockCycles(env.clk, 3)
    held = (int(dut.m_axis_tdata.value), int(dut.m_axis_tlast.value))
    task = cocotb.start_soon(env.ini.abort())
    for _ in range(40):
        await RisingEdge(env.clk)
        assert dut.m_axis_tvalid.value == 1, "held beat withdrawn"
        assert (int(dut.m_axis_tdata.value), int(dut.m_axis_tlast.value)) == held
        assert dut.rsp_valid.value == 0, "aborted before the packet was terminated"
    env.cmd_sink.ready_prob = 1.0
    assert await task == (0, 0, c2.tid, 0) and env.ini.last_abort
    body, end = await env.cmd_sink.recv()
    assert end == EEP and len(body) >= 3 and c2.build().startswith(body), body.hex()

    # Normal operation afterwards.
    c3 = cmd(WR | R | I, addr=0x10, length=2, data=b"\x01\x02", tid=0x57)
    await env.issue(c3)
    assert await env.cmd_sink.recv() == (c3.build(), EOP)
    env.rep_src.send(rm.build_reply(c3, 0, with_path=False), EOP)
    assert await env.response() == (0, 0, c3.tid, 0)
    assert env.unexpected == 0


@cocotb.test()
async def abort_reply_wait_and_reception(dut):
    """ABORT while waiting for a reply (no timeout), while receiving reply
    data and while padding a truncated reply: one aborted response, the
    rest of the reply drained, then normal use."""
    env = Env(dut)
    await env.start(timeout=0)
    data = bytes(range(32))
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=32, tid=0x0A0A, ila=0x22)
    good = rm.build_reply(rd, 0, data, with_path=False)

    # Waiting forever for a reply.
    await env.issue(rd)
    await env.cmd_sink.recv()
    await ClockCycles(env.clk, 100)
    assert dut.rsp_valid.value == 0
    assert await env.ini.abort() == (0, 0, rd.tid, 0) and env.ini.last_abort
    env.rep_src.send(good, EOP)
    await env.rep_src.wait_idle()
    await ClockCycles(env.clk, 20)
    assert env.unexpected == 1, "late reply after abort not discarded"
    assert env.ini.rd_queue.empty() and not env.ini.take_partial()

    # Receiving reply data with m_rd stalled.
    env.ini.ready_prob = 0.0
    await env.issue(rd)
    await env.cmd_sink.recv()
    env.rep_src.send(good, EOP)
    await wait_state(env.clk, dut.rstate, R_DATA, "rstate R_DATA")
    await ClockCycles(env.clk, 10)
    task = cocotb.start_soon(env.ini.abort())
    await ClockCycles(env.clk, 5)
    env.ini.ready_prob = 1.0
    assert await task == (0, 0, rd.tid, 0) and env.ini.last_abort
    await env.rep_src.wait_idle()
    await ClockCycles(env.clk, 20)
    part = env.ini.take_partial()
    assert len(part) < len(data) and data.startswith(part), part.hex()
    assert env.ini.rd_queue.empty() and dut.rsp_valid.value == 0
    assert env.unexpected == 1, "drained reply counted as unexpected"

    # Padding a truncated reply, then m_rd stalled.
    await env.issue(rd)
    await env.cmd_sink.recv()
    env.rep_src.send(good[:14], EOP)
    await wait_state(env.clk, dut.rstate, R_PAD, "rstate R_PAD")
    env.ini.ready_prob = 0.0
    await ClockCycles(env.clk, 5)
    task = cocotb.start_soon(env.ini.abort())
    await ClockCycles(env.clk, 5)
    env.ini.ready_prob = 1.0
    assert await task == (0, 0, rd.tid, 0) and env.ini.last_abort
    await ClockCycles(env.clk, 20)
    part = env.ini.take_partial()
    assert len(part) < len(data) and part == (data[:2] + bytes(30))[:len(part)], part.hex()
    assert env.ini.rd_queue.empty() and dut.rsp_valid.value == 0

    # Normal operation afterwards.
    await env.issue(rd)
    await env.cmd_sink.recv()
    env.rep_src.send(good, EOP)
    assert await env.response() == (0, 0, rd.tid, 32)
    assert await env.rd_data() == data
    assert env.unexpected == 1


@cocotb.test()
async def abort_vs_completion_race(dut):
    """ABORT raised at every point around a reply: exactly one response,
    aborted or normal, never both."""
    env = Env(dut)
    await env.start(timeout=0)
    data = b"\x11\x22\x33\x44"
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x0C0C, ila=0x22)
    good = rm.build_reply(rd, 0, data, with_path=False)
    outcomes = set()
    for delay in range(0, 40):
        u0 = env.unexpected
        await env.issue(rd)
        await env.cmd_sink.recv()
        env.rep_src.send(good, EOP)
        await ClockCycles(env.clk, delay)
        r = await env.ini.abort()
        if env.ini.last_abort:
            assert r == (0, 0, rd.tid, 0), (delay, r)
        else:
            assert r == (0, 0, rd.tid, 4), (delay, r)
        await env.rep_src.wait_idle()
        await ClockCycles(env.clk, 20)
        assert dut.rsp_valid.value == 0, f"delay {delay}: second response"
        got = env.ini.rd_queue.get_nowait() if not env.ini.rd_queue.empty() else None
        if not env.ini.last_abort:
            assert got == data, (delay, got)
        part = env.ini.take_partial()
        assert data.startswith(part), (delay, r, env.ini.last_abort, got, part)
        assert env.ini.rd_queue.empty()
        assert env.unexpected - u0 <= int(env.ini.last_abort), delay
        outcomes.add(env.ini.last_abort)
    assert outcomes == {0, 1}, outcomes


@cocotb.test()
async def abort_timeout_reply_race(dut):
    """ABORT, timeout expiry and a matching reply header landing within a
    few cycles of each other, swept: exactly one response, consistent with
    the m_rd data."""
    tmo = 60
    env = Env(dut)
    await env.start(timeout=tmo)
    data = bytes([0x5A, 0xA5, 0x01, 0x02])
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x0ABC, ila=0x22)
    good = rm.build_reply(rd, 0, data, with_path=False)
    outcomes = set()

    async def send_later(delay):
        await ClockCycles(env.clk, delay)
        env.rep_src.send(good, EOP)

    for d in range(tmo - 16, tmo + 2):
        for a in sorted({d + 9, d + 11, d + 12, d + 13, tmo - 1, tmo, tmo + 1}):
            u0 = env.unexpected
            await env.issue(rd)
            await env.cmd_sink.recv()
            sender = cocotb.start_soon(send_later(d))
            await ClockCycles(env.clk, a)
            st, err, tid, ln = await env.ini.abort()
            ab = env.ini.last_abort
            where = (d, a, ab, err, ln)
            assert (st, tid) == (0, rd.tid), where
            if ab or err == ERR_TIMEOUT:
                assert ln == 0 and (err == 0 or not ab), where
            else:
                assert (err, ln) == (0, 4), where
                assert await env.rd_data() == data, where
            await sender
            await env.rep_src.wait_idle()
            await ClockCycles(env.clk, 20)
            assert dut.rsp_valid.value == 0, f"{where}: second response"
            if ab and not env.ini.rd_queue.empty():
                # Aborted after the last data byte, before the data CRC.
                assert env.ini.rd_queue.get_nowait() == data, where
            assert data.startswith(env.ini.take_partial()), where
            assert env.ini.rd_queue.empty(), f"{where}: stray m_rd packet"
            assert env.unexpected - u0 <= 1, where
            outcomes.add((ab, err))
    assert outcomes == {(1, 0), (0, ERR_TIMEOUT), (0, 0)}, outcomes


@cocotb.test()
async def abort_stops_write_data(dut):
    """ABORT with write data on offer and the output stalled: no s_wr byte
    is taken once the abort is seen; the packet ends with EEP after the
    bytes already taken."""
    env = Env(dut)
    await env.start()
    c = cmd(WR | R | I, addr=0x100, length=10, data=bytes(range(10)), tid=0x58)
    await env.issue(dataclasses.replace(c, data=c.data[:3]))
    await wait_state(env.clk, dut.tstate, T_DATA, "tstate T_DATA")
    await ClockCycles(env.clk, 30)
    # Byte 3 fills the stalled output register; byte 4 stays on offer.
    env.cmd_sink.ready_prob = 0.0
    env.ini.wr_queue.put_nowait(c.data[3:])
    await ClockCycles(env.clk, 20)
    assert dut.s_wr_tvalid.value == 1 and dut.s_wr_tready.value == 0
    taken = 0

    async def count():
        nonlocal taken
        while True:
            await RisingEdge(env.clk)
            if dut.s_wr_tvalid.value == 1 and dut.s_wr_tready.value == 1:
                taken += 1

    mon = cocotb.start_soon(count())
    task = cocotb.start_soon(env.ini.abort())
    await ClockCycles(env.clk, 5)
    env.cmd_sink.ready_prob = 1.0
    assert await task == (0, 0, c.tid, 0) and env.ini.last_abort
    await ClockCycles(env.clk, 20)
    mon.cancel()
    assert taken == 0, f"{taken} s_wr bytes taken after abort"
    body, end = await env.cmd_sink.recv()
    assert (body, end) == (c.build()[:len(c.header()) + 4], EEP), body.hex()


@cocotb.test()
async def abort_stops_write_data_on_offer(dut):
    """Output free, data starved, and a byte offered one or two cycles after
    the abort is raised (the cycle the abort is first seen, and the next):
    it is not taken. s_wr is driven by hand (the driver stays idle)."""
    env = Env(dut)
    await env.start()
    for off in (1, 2):
        c = cmd(WR | R | I, addr=0x100, length=10, data=bytes(range(10)), tid=0x60 + off)
        await env.issue(dataclasses.replace(c, data=c.data[:3]))
        await wait_state(env.clk, dut.tstate, T_DATA, "tstate T_DATA")
        await ClockCycles(env.clk, 30)
        await FallingEdge(env.clk)
        task = cocotb.start_soon(env.ini.abort())
        for _ in range(off):
            await FallingEdge(env.clk)
        dut.s_wr_tdata.value = 0xEE
        dut.s_wr_tvalid.value = 1
        taken = 0
        while not task.done():
            await RisingEdge(env.clk)
            if dut.s_wr_tvalid.value == 1 and dut.s_wr_tready.value == 1:
                taken += 1
        dut.s_wr_tvalid.value = 0
        assert await task == (0, 0, c.tid, 0) and env.ini.last_abort
        assert taken == 0, f"offset {off}: s_wr byte taken after abort"
        body, end = await env.cmd_sink.recv()
        assert (body, end) == (c.build()[:len(c.header()) + 3], EEP), (off, body.hex())


@cocotb.test()
async def abort_after_noreply_eop_presented(dut):
    """ABORT while a no-reply command's EOP is presented but stalled: the
    packet is complete (the target will execute it), so the command
    completes normally with one response, not aborted."""
    env = Env(dut)
    await env.start()
    c = cmd(WR | I, addr=0x20, length=2, data=bytes([1, 2]), tid=0x59)
    await env.issue(c)
    for _ in range(500):
        await FallingEdge(env.clk)
        if dut.m_axis_tvalid.value == 1 and dut.m_axis_tlast.value == 1:
            env.cmd_sink.ready_prob = 0.0
            dut.m_axis_tready.value = 0
            break
    else:
        raise AssertionError("EOP not presented")
    task = cocotb.start_soon(env.ini.abort())
    for _ in range(20):
        await RisingEdge(env.clk)
        assert dut.m_axis_tvalid.value == 1 and dut.m_axis_tlast.value == 1
        assert dut.rsp_valid.value == 0
    env.cmd_sink.ready_prob = 1.0
    assert await task == (0, 0, c.tid, 0) and not env.ini.last_abort
    assert await env.cmd_sink.recv() == (c.build(), EOP)
    await ClockCycles(env.clk, 20)
    assert dut.rsp_valid.value == 0 and dut.idle.value == 1


@cocotb.test()
async def abort_ignored_while_idle(dut):
    """ABORT while idle has no effect on the next command."""
    env = Env(dut)
    await env.start()
    dut.cmd_abort.value = 1
    await ClockCycles(env.clk, 20)
    dut.cmd_abort.value = 0
    c = cmd(WR | R | I, addr=0x10, length=1, data=b"\x05", tid=0x77)
    await env.issue(c)
    assert await env.cmd_sink.recv() == (c.build(), EOP)
    env.rep_src.send(rm.build_reply(c, 0, with_path=False), EOP)
    assert await env.response() == (0, 0, c.tid, 0)


@cocotb.test()
async def abort_response_waits_for_eep(dut):
    """ABORT with the output stalled once the EEP is presented: no response
    until the EEP has been taken."""
    env = Env(dut)
    await env.start()
    full = cmd(WR | R | I, addr=0x100, length=10, data=bytes(range(10)), tid=0x58)
    await env.issue(dataclasses.replace(full, data=full.data[:3]))
    await wait_state(env.clk, dut.tstate, T_DATA, "tstate T_DATA")
    await ClockCycles(env.clk, 10)
    env.cmd_sink.ready_prob = 0.0
    await ClockCycles(env.clk, 2)
    task = cocotb.start_soon(env.ini.abort())
    for _ in range(40):
        await RisingEdge(env.clk)
        assert dut.rsp_valid.value == 0, "response before the EEP was taken"
    assert (int(dut.m_axis_tvalid.value), int(dut.m_axis_tlast.value),
            int(dut.m_axis_tuser.value)) == (1, 1, 1), "EEP not held"
    env.cmd_sink.ready_prob = 1.0
    assert await task == (0, 0, full.tid, 0) and env.ini.last_abort
    assert await env.cmd_sink.recv() == (full.build()[:len(full.header()) + 3], EEP)
    assert env.unexpected == 0


@cocotb.test()
async def abort_with_final_reply_character(dut):
    """ABORT and the end of the reply, in each receive state that takes an
    end marker (data, data CRC, EOP): with gap 0 the abort is registered in
    the cycle the marker arrives, with gaps 1 and 2 before it. One response,
    aborted, and nothing counted as unexpected."""
    env = Env(dut)
    await env.start(timeout=0)
    data = b"\x11\x22\x33\x44"
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x0D0D, ila=0x22)
    good = rm.build_reply(rd, 0, data, with_path=False)
    for name, body, state in [("in data", good[:14], R_DATA),
                              ("before the data CRC", good[:16], R_DCRC),
                              ("after the data CRC", good, R_EOP)]:
        for gap in range(3):
            what = f"{name}, gap {gap}"
            u0 = env.unexpected
            await env.issue(rd)
            await env.cmd_sink.recv()
            env.rep_src.send(body, None)
            await wait_state(env.clk, dut.rstate, state, what)
            await env.rep_src.wait_idle()
            await ClockCycles(env.clk, 2)
            assert int(dut.rstate.value) == state, what
            task = cocotb.start_soon(env.ini.abort())
            await ClockCycles(env.clk, gap + 1)
            env.rep_src.send(b"", EOP)
            assert await task == (0, 0, rd.tid, 0) and env.ini.last_abort, what
            await env.rep_src.wait_idle()
            await ClockCycles(env.clk, 20)
            assert dut.rsp_valid.value == 0, f"{what}: second response"
            if not env.ini.rd_queue.empty():
                assert env.ini.rd_queue.get_nowait() == data, what
            assert data.startswith(env.ini.take_partial()), what
            assert env.unexpected == u0, what
            assert int(dut.rstate.value) == 0, what


@cocotb.test()
async def empty_packets_counted(dut):
    """An empty packet (EOP or EEP alone) is discarded as an incomplete
    header (cause 2 or 3), also while a reply is awaited, without a
    response; the reply that follows is accepted. (In rmap_node the
    demultiplexer sends such packets to m_oth.)"""
    env = Env(dut)
    await env.start(timeout=0)
    rd = cmd(rm.CMD_READ_INC, addr=0x40, length=4, tid=0x0E0E, ila=0x22)
    data = b"\xA1\xB2\xC3\xD4"
    await env.issue(rd)
    await env.cmd_sink.recv()
    for end in (EOP, EEP, EOP):
        env.rep_src.send(b"", end)
    await env.rep_src.wait_idle()
    await ClockCycles(env.clk, 20)
    assert env.causes == [rm.INI_DROP_HDR_EOP, rm.INI_DROP_HDR_EEP, rm.INI_DROP_HDR_EOP], env.causes
    assert dut.rsp_valid.value == 0
    env.rep_src.send(rm.build_reply(rd, 0, data, with_path=False), EOP)
    assert await env.response() == (0, 0, rd.tid, 4)
    assert await env.rd_data() == data
    assert env.unexpected == 3
