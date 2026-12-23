# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb interoperability regression for rtl/rmap_node.v against
gen740/spw_rmap, an RMAP implementation written independently of this
repository.

The packets come from tests/interop/gen740_corpus.json, built by gen740's
packet builders (tests/interop/gen_corpus.py explains how and lists gen740's
deviations from the standard). Nothing here builds a packet with
rmap_model.py: the node is checked byte for byte against gen740.

- gen740_initiator_to_target: gen740 commands into the target. Each reply
  must equal the expected reply byte for byte, stat_done must report the
  expected status once per command, memory must hold the written data and
  single-address writes must reach the bus byte by byte in order. With
  MEM_BURST > 1 the same packets must give the same results over AXI4.
- initiator_to_gen740_target: the initiator, given each command's
  parameters, must send gen740's command bytes. gen740's reply is fed back
  and the response (status, errors, rsp_len, read data) and any discard
  checked.
"""

from __future__ import annotations

import json
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

from rmap_model import EOP, Command, Memory
from sim_models import (InitiatorDriver, NCharSink, NCharSource, check_bursts_used, heartbeat,
                        target_memory)

CORPUS = json.loads((Path(__file__).resolve().parent / "interop" /
                     "gen740_corpus.json").read_text())
CFG = CORPUS["config"]
TIMEOUT = 4000          # cycles: discarded replies end in a timeout


class Env:
    def __init__(self, dut, stall=0.0, seed=1):
        self.dut = dut
        self.clk = dut.clk
        self.mem = Memory()
        self.tx = NCharSink(dut, "m_axis", self.clk, 1.0 - stall, seed)
        self.rx = NCharSource(dut, "s_axis", self.clk, stall, seed + 1)
        self.oth_out = NCharSink(dut, "m_oth", self.clk, 1.0, seed + 2)
        self.oth_in = NCharSource(dut, "s_oth", self.clk, 0.0, seed + 3)
        self.axil = target_memory(dut, self.clk, self.mem, stall, seed + 4)
        self.ini = InitiatorDriver(dut, self.clk, "", stall, 1.0 - stall, seed + 5)
        self.unexpected = []    # ini_stat_unexpected causes
        self.done = []          # tgt_stat_done statuses

    async def start(self):
        dut = self.dut
        assert int(dut.ADDR_WIDTH.value) == CFG["addr_width"]
        assert int(dut.VERIFY_BYTES.value) == CFG["verify_bytes"]
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(dut, 500.0, "rmap_node interop"))
        dut.cfg_tla.value = CFG["tla"]
        dut.cfg_key.value = CFG["key"]
        dut.cfg_timeout.value = TIMEOUT
        dut.hold.value = 0
        dut.tgt_enable.value = 1
        dut.rst.value = 1
        await ClockCycles(self.clk, 5)
        dut.rst.value = 0
        cocotb.start_soon(self._auth())
        cocotb.start_soon(self._stats())
        await ClockCycles(self.clk, 2)

    async def _auth(self):
        while True:
            await RisingEdge(self.clk)
            self.dut.auth_ok.value = 1
            self.dut.auth_ack.value = self.dut.auth_req.value

    async def _stats(self):
        while True:
            await RisingEdge(self.clk)
            if self.dut.ini_stat_unexpected.value == 1:
                self.unexpected.append(int(self.dut.ini_stat_unexpected_cause.value))
            if self.dut.tgt_stat_done.value == 1:
                self.done.append(int(self.dut.tgt_stat_status.value))
            assert self.dut.tgt_stat_drop.value == 0, "target dropped a gen740 command"


def load(mem: Memory, chunks):
    for start, data in chunks:
        for i, b in enumerate(bytes.fromhex(data)):
            mem.write(start + i, b)


def lane_writes(log) -> list[list[int]]:
    """Memory writes as [address, byte] per strobed lane, in order."""
    return [[aw + lane, (data >> (8 * lane)) & 0xFF]
            for aw, data, strb in log for lane in range(4) if strb >> lane & 1]


async def wait_done(env, n: int, name: str):
    for _ in range(200000):
        if len(env.done) >= n:
            return
        await RisingEdge(env.clk)
    raise AssertionError(f"{name}: no stat_done")


async def quiesce(env):
    await ClockCycles(env.clk, 1000)
    assert env.tx.empty(), "packet left on m_axis"
    assert env.oth_out.empty(), "packet routed to m_oth"


@cocotb.test()
async def gen740_initiator_to_target(dut):
    """gen740 commands -> target: replies byte-equal to gen740's."""
    env = Env(dut, stall=0.2, seed=3)
    await env.start()
    for case in CORPUS["target"]:
        name = case["name"]
        load(env.mem, case["preload"])
        expect = dict(env.mem.data)
        load(Memory(expect), case["memory"])
        log0, done0 = len(env.axil.log), len(env.done)
        env.rx.send(bytes.fromhex(case["command"]), EOP)
        if case["reply"] is not None:
            body, end = await env.tx.recv(timeout_cycles=200000)
            assert end == EOP, name
            assert body.hex() == case["reply"], f"{name}\n got  {body.hex()}\n want {case['reply']}"
        else:
            await env.rx.wait_idle()
            await ClockCycles(env.clk, 300)
            assert env.tx.empty(), f"{name}: unexpected reply"
        await wait_done(env, done0 + 1, name)
        assert env.done[done0:] == [case["status"]], f"{name}: stat_done {env.done[done0:]}"
        assert env.oth_out.empty(), f"{name}: packet routed to m_oth"
        assert env.mem.data == expect, f"{name}: memory"
        if case["write_seq"] is not None:
            assert lane_writes(env.axil.log[log0:]) == case["write_seq"], f"{name}: write order"
    await quiesce(env)
    assert len(env.done) == len(CORPUS["target"]), "extra stat_done"
    check_bursts_used(dut, env.axil)
    assert env.unexpected == [], env.unexpected


@cocotb.test()
async def initiator_to_gen740_target(dut):
    """Initiator commands equal gen740's; gen740 replies are understood."""
    env = Env(dut, stall=0.2, seed=5)
    await env.start()
    for case in CORPUS["initiator"]:
        name, p, want = case["name"], case["params"], case["response"]
        c = Command(code=p["code"], addr=p["addr"], length=p["length"],
                    data=bytes.fromhex(p["data"]), tla=p["tla"], key=p["key"], ila=p["ila"],
                    tid=p["tid"], ext=p["ext"], reply_addr=bytes.fromhex(p["reply_addr"]),
                    path=bytes.fromhex(p["path"]))
        unexp0 = len(env.unexpected)
        await env.ini.issue(c)
        body, end = await env.tx.recv(timeout_cycles=200000)
        assert end == EOP, name
        assert body.hex() == case["command"], \
            f"{name}\n got  {body.hex()}\n want {case['command']}"
        if case["reply"] is not None:
            env.rx.send(bytes.fromhex(case["reply"]), EOP)
        st, err, tid, ln = await env.ini.response()
        data = await env.ini.rd_data() if ln else b""
        assert (st, err, tid) == (want["status"], want["err"], p["tid"]), \
            f"{name}: status {st} err {err:#x} tid {tid:#x}"
        assert ln == len(data) == len(want["data"]) // 2, f"{name}: rsp_len {ln}"
        assert data.hex() == want["data"], f"{name}: read data"
        await ClockCycles(env.clk, 20)
        cause = [want["discard_cause"]] if "discard_cause" in want else []
        assert env.unexpected[unexp0:] == cause, f"{name}: discards {env.unexpected[unexp0:]}"
    await quiesce(env)
    assert env.ini.rd_queue.empty() and not env.ini.rd_partial, "m_rd data left over"
    assert env.done == [], "target saw a command"
