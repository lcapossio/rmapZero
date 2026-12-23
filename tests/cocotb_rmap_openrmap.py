# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""cocotb interoperability regression: rtl/rmap_node.v with OpenRMAP's
omap_core (third_party/openrmap), an RMAP target and initiator in VHDL
written independently of this repository, simulated as the netlist GHDL
synthesises from it (tests/interop/openrmap_netlist.py).

tb/rmap_openrmap_tb.v brings out the packet ports of both cores; the bench
carries packets between them as a SpaceWire network would (Link): each
packet is recorded, its leading address bytes are removed and the rest is
delivered, with random back-pressure on every stream.

- a4_node_initiator_to_omap / a4_omap_initiator_to_node: the four Annex A.4
  command/reply pairs (tests/ecss_vectors.py, literal bytes from the
  standard), each core initiating towards the other. Every packet on the
  wire must equal the standard's bytes.
- random_node_initiator_to_omap / random_omap_initiator_to_node: random
  reads, writes and read-modify-writes, with target paths, reply addresses
  and invalid keys and logical addresses. Packets, responses, indications
  and both memories are checked against rmap_model, so OpenRMAP's packet
  builders and target also cross-check the reference model.
- concurrent: both directions at once, OpenRMAP with several commands
  outstanding.
- choices: where the two cores' documented choices differ (verify buffer,
  address width, single-address alignment, status precedence), each side
  must behave as its own documentation says.
- faults: link faults on commands and replies (Link.faults) and memory
  errors on both buses, in both directions. Targets answer link faults as
  rmap_model says and memory errors as their documentation says; each
  initiator must handle what arrives.
"""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.queue import Queue
from cocotb.triggers import ClockCycles, RisingEdge
from cocotbext.axi import AxiBus, AxiRam

import ecss_vectors as ev
import rmap_model as rm
from rmap_model import EOP, Command, Memory, TargetConfig, TargetModel
from sim_models import (InitiatorDriver, NCharSink, NCharSource, check_bursts_used, heartbeat,
                        target_memory, wait_ready)

sys.path.insert(0, str(Path(__file__).resolve().parent / "interop"))
import openrmap_netlist  # noqa: E402

R, W, V, I = rm.FLAG_REPLY, rm.CMD_WRITE, rm.FLAG_VERIFY, rm.FLAG_INC
NODE_TLA, NODE_KEY = 0xFE, 0x5A
NODE_CFG = TargetConfig(tla=NODE_TLA, key=NODE_KEY, addr_width=32, verify_bytes=8,
                        mem_burst=json.loads(os.environ.get("RMAP_PARAMS", "{}")).get("MEM_BURST", 1))
# omap_core as configured by its generics (openrmap_netlist.GENERICS and the
# defaults): logical address 0xFE, key 0x00, 32-bit AXI address (the bench
# memory decodes 16 bits; random addresses stay below 64 KiB), 256-byte
# buffer, every window open.
OMAP_MEM = 1 << 16
OMAP_CFG = TargetConfig(tla=0xFE, key=0x00, addr_width=32, verify_bytes=256)
NODE_TIMEOUT = 20000    # cycles
DEADLINE = 400000       # cycles to wait for any one event


async def wait_for(clk, cond, what: str, cycles: int = DEADLINE):
    for _ in range(cycles):
        if cond():
            return
        await RisingEdge(clk)
    raise AssertionError(f"timeout waiting for {what}")


class Link:
    """One direction of the network: records each packet from src as
    (prefix, body, end), removes the prefix (the leading path address bytes,
    0x00 to 0x1F, or the next count queued in strip) and delivers the body
    to dst. Commands and replies are recorded apart, as sent. A function
    queued in faults["cmd"] / faults["rep"] alters the next command / reply
    on its way: f(body, end) -> (body, end)."""

    def __init__(self, clk, src: NCharSink, dst: NCharSource):
        self.clk, self.src, self.dst = clk, src, dst
        self.strip: list[int] = []
        self.cmds: list = []
        self.reps: list = []
        self.faults: dict[str, list] = {"cmd": [], "rep": []}
        cocotb.start_soon(self._run())

    async def _run(self):
        while True:
            body, end = await self.src.queue.get()
            if self.strip:
                n = self.strip.pop(0)
            else:
                n = 0
                while n < len(body) and body[n] < 0x20:
                    n += 1
            rest = body[n:]
            is_cmd = len(rest) > 2 and rest[2] >> 6 == 0b01
            (self.cmds if is_cmd else self.reps).append((body[:n], rest, end))
            faults = self.faults["cmd" if is_cmd else "rep"]
            if faults:
                rest, end = faults.pop(0)(rest, end)
            self.dst.send(rest, end)

    async def cmd(self, what="command"):
        await wait_for(self.clk, lambda: self.cmds, what)
        return self.cmds.pop(0)

    async def rep(self, what="reply"):
        await wait_for(self.clk, lambda: self.reps, what)
        return self.reps.pop(0)


class OmapInitiator:
    """Drives omap_core's initiator (S_Req, S_ReqData) and collects its
    confirmations (M_Conf) with the reply data (M_RepData) before each."""

    def __init__(self, dut, clk, idle_prob=0.0, ready_prob=1.0, seed=21):
        self.dut, self.clk = dut, clk
        self.idle_prob, self.ready_prob = idle_prob, ready_prob
        self.rng = random.Random(seed)
        self.wr: Queue = Queue()
        self.raw_confs: list = []     # (tid, instr, status, len, error)
        self.rd: list = []            # M_RepData beats (byte, tlast)
        dut.o_req_valid.value = 0
        dut.o_reqdata_tvalid.value = 0
        dut.o_reqdata_tdata.value = 0
        dut.o_conf_ready.value = 0
        dut.o_repdata_tready.value = 0
        cocotb.start_soon(self._wr_driver())
        cocotb.start_soon(self._monitor())

    async def request(self, c: Command):
        d = self.dut
        d.o_req_code.value = c.code
        d.o_req_tgtaddr.value = int.from_bytes(c.path[::-1], "big") if c.path else 0
        d.o_req_tgtaddrlen.value = len(c.path)
        d.o_req_tla.value = c.tla
        d.o_req_key.value = c.key
        d.o_req_replyaddr.value = int.from_bytes(c.reply_addr[::-1], "big") if c.reply_addr else 0
        d.o_req_replyaddrlen.value = len(c.reply_addr)
        d.o_req_ila.value = c.ila
        d.o_req_tid.value = c.tid
        d.o_req_addr.value = (c.ext << 32) | c.addr
        d.o_req_len.value = c.length
        d.o_req_valid.value = 1
        await wait_ready(self.clk, d.o_req_ready, "OpenRMAP S_Req")
        d.o_req_valid.value = 0
        if rm.carries_data(c.code) and c.length:
            self.wr.put_nowait(c.data)

    async def _wr_driver(self):
        d = self.dut
        while True:
            data = await self.wr.get()
            for b in data:
                while self.idle_prob and self.rng.random() < self.idle_prob:
                    d.o_reqdata_tvalid.value = 0
                    await RisingEdge(self.clk)
                d.o_reqdata_tdata.value = b
                d.o_reqdata_tvalid.value = 1
                await wait_ready(self.clk, d.o_reqdata_tready, "OpenRMAP S_ReqData beat")
            d.o_reqdata_tvalid.value = 0

    async def _monitor(self):
        """M_Conf and M_RepData are independent streams (a confirmation can
        be taken before its last data byte), so they are collected apart."""
        d = self.dut
        while True:
            d.o_repdata_tready.value = int(self.rng.random() < self.ready_prob)
            d.o_conf_ready.value = int(self.rng.random() < self.ready_prob)
            await RisingEdge(self.clk)
            if d.o_repdata_tvalid.value == 1 and d.o_repdata_tready.value == 1:
                self.rd.append((int(d.o_repdata_tdata.value), int(d.o_repdata_tlast.value)))
            if d.o_conf_valid.value == 1 and d.o_conf_ready.value == 1:
                self.raw_confs.append((int(d.o_conf_tid.value), int(d.o_conf_instr.value),
                                       int(d.o_conf_status.value), int(d.o_conf_len.value),
                                       int(d.o_conf_error.value)))

    @property
    def confs(self):
        return self.raw_confs

    async def conf(self, what="confirmation", cycles=DEADLINE):
        """Next confirmation with its read data: the confirmed Data Length
        of M_RepData bytes for a read or RMW reply, the last with TLast."""
        await wait_for(self.clk, lambda: self.raw_confs, what, cycles)
        tid, instr, status, ln, error = self.raw_confs.pop(0)
        n = ln if not instr & 0x20 and error == 0 else 0
        await wait_for(self.clk, lambda: len(self.rd) >= n, f"{what}: reply data")
        beats, self.rd = self.rd[:n], self.rd[n:]
        tlast_ok = [last for _, last in beats] == [0] * (n - 1) + [1] if n else True
        return tid, instr, status, ln, error, bytes(b for b, _ in beats), tlast_ok

    async def drain(self) -> bytes:
        """M_RepData bytes not claimed by a confirmation (the data of a
        reply confirmed with a data error)."""
        await ClockCycles(self.clk, 200)
        data, self.rd = bytes(b for b, _ in self.rd), []
        return data


class Env:
    def __init__(self, dut, stall=0.0, seed=1):
        self.dut = dut
        self.clk = clk = dut.clk
        self.rng = random.Random(seed)
        # rmap_node side
        self.mem = Memory()
        self.axil = target_memory(dut, clk, self.mem, stall, seed + 1)
        self.ini = InitiatorDriver(dut, clk, "", stall, 1.0 - stall, seed + 2)
        self.oth = NCharSink(dut, "m_oth", clk, 1.0, seed + 3)
        # omap_core side
        self.ram = AxiRam(AxiBus.from_prefix(dut, "omap_axi"), clk, dut.rst, size=OMAP_MEM)
        self.omap_err_words: set[int] = set()   # word addresses: SLVERR on any access
        self.omap_werr_words: set[int] = set()  # word addresses: SLVERR on writes
        self._wrap_ram()
        self.oini = OmapInitiator(dut, clk, stall, 1.0 - stall, seed + 4)
        self.usr = NCharSink(dut, "omap_usr", clk, 1.0, seed + 5)
        # network
        self.to_omap = Link(clk, NCharSink(dut, "m_axis", clk, 1.0 - stall, seed + 6),
                            NCharSource(dut, "omap_rx", clk, stall, seed + 7))
        self.to_node = Link(clk, NCharSink(dut, "omap_tx", clk, 1.0 - stall, seed + 8),
                            NCharSource(dut, "s_axis", clk, stall, seed + 9))
        # statistics
        self.node_done: list[int] = []        # tgt_stat_done statuses
        self.node_unexpected: list[int] = []  # ini_stat_unexpected causes
        self.omap_ind: list[tuple] = []       # (status, replied)
        self.node_drops: list[int] = []       # tgt_stat_drop causes

    async def start(self):
        dut = self.dut
        # The testbench's omap_core address width is the netlist's generic.
        assert int(dut.O_ADDR_WIDTH.value) == openrmap_netlist.GENERICS["AxiAddrWidth_g"]
        cocotb.start_soon(Clock(self.clk, 10, unit="ns").start())
        cocotb.start_soon(heartbeat(dut, 500.0, "rmap_node + omap_core"))
        dut.cfg_tla.value = NODE_TLA
        dut.cfg_key.value = NODE_KEY
        dut.cfg_timeout.value = NODE_TIMEOUT
        dut.hold.value = 0
        dut.tgt_enable.value = 1
        dut.ini_abort.value = 0
        dut.m_oth_tready.value = 1
        dut.rst.value = 1
        await ClockCycles(self.clk, 10)
        dut.rst.value = 0
        cocotb.start_soon(self._auth())
        cocotb.start_soon(self._stats())
        await ClockCycles(self.clk, 10)

    async def _auth(self):
        while True:
            await RisingEdge(self.clk)
            self.dut.auth_ok.value = 1
            self.dut.auth_ack.value = self.dut.auth_req.value

    async def _stats(self):
        d = self.dut
        while True:
            await RisingEdge(self.clk)
            if d.tgt_stat_done.value == 1:
                self.node_done.append(int(d.tgt_stat_status.value))
            if d.ini_stat_unexpected.value == 1:
                self.node_unexpected.append(int(d.ini_stat_unexpected_cause.value))
            if d.o_ind_valid.value == 1:
                self.omap_ind.append((int(d.o_ind_status.value), int(d.o_ind_replied.value)))
            if d.tgt_stat_drop.value == 1:
                self.node_drops.append(int(d.tgt_stat_drop_cause.value))

    def _wrap_ram(self):
        """SLVERR for accesses to omap_err_words (cocotbext-axi answers a
        beat whose access raises with SLVERR)."""
        def hit(address, length, words):
            return any((a & ~3) % OMAP_MEM in words for a in range(address, address + length))

        wr, rd = self.ram.write_if._write, self.ram.read_if._read

        async def write(address, data):
            if hit(address, len(data), self.omap_err_words | self.omap_werr_words):
                raise OSError("injected write error")
            await wr(address, data)

        async def read(address, length):
            if hit(address, length, self.omap_err_words):
                raise OSError("injected read error")
            return await rd(address, length)

        self.ram.write_if._write, self.ram.read_if._read = write, read

    def fill_omap(self, rng):
        data = bytes(rng.randrange(256) for _ in range(OMAP_MEM))
        self.ram.write(0, data)
        return Memory(dict(enumerate(data)))

    def check_omap_mem(self, shadow: Memory, what: str):
        got = self.ram.read(0, OMAP_MEM)
        want = bytes(shadow.read(a) for a in range(OMAP_MEM))
        if got != want:
            bad = next(a for a in range(OMAP_MEM) if got[a] != want[a])
            raise AssertionError(f"{what}: omap memory differs at {bad:#06x}")

    async def quiesce(self):
        await ClockCycles(self.clk, 2000)
        for name, link in (("to_omap", self.to_omap), ("to_node", self.to_node)):
            assert not link.cmds and not link.reps, f"{name}: unchecked packets"
        assert self.oth.empty(), "rmap_node routed a packet to m_oth"
        assert self.usr.empty(), "omap_core passed a packet to its user port"
        assert not self.oini.confs and not self.oini.rd, "unchecked omap confirmations or data"
        assert self.ini.rd_queue.empty() and not self.ini.rd_partial, "m_rd data left over"
        assert self.node_drops == [], f"rmap_node target dropped packets {self.node_drops}"


def split_reply(c: Command, pkt: bytes) -> tuple[bytes, bytes]:
    """(reply SpaceWire address, rest) of a reply built by rm.build_reply."""
    n = len(rm.strip_reply_address(c.padded_reply_addr)) if c.reply_addr else 0
    return pkt[:n], pkt[n:]


# ---------------------------------------------------------------------------
# Annex A.4
# ---------------------------------------------------------------------------

def a4_preload(mem_write):
    for i, b in enumerate(ev.A4_DATA0 + ev.A4_DATA1):
        mem_write(ev.A4_MEM_BASE + i, b)


@cocotb.test()
async def a4_node_initiator_to_omap(dut):
    """rmap_node sends the Annex A.4 commands to omap_core; both packets of
    every pair equal the standard's bytes."""
    env = Env(dut)
    await env.start()
    for i, b in enumerate(ev.A4_DATA0 + ev.A4_DATA1):
        env.ram.write((ev.A4_MEM_BASE + i) % OMAP_MEM, bytes([b]))
    for pair in ev.A4_PAIRS:
        c = rm.parse_command(pair.command, pair.target_path)
        env.to_omap.strip.append(len(pair.target_path))
        env.to_node.strip.append(pair.reply_path_len)
        await env.ini.issue(c)
        prefix, body, end = await env.to_omap.cmd(pair.name)
        assert (prefix, body, end) == (pair.target_path, pair.command, EOP), pair.name
        prefix, body, end = await env.to_node.rep(pair.name)
        assert prefix + body == pair.reply and end == EOP, \
            f"{pair.name}\n got  {(prefix + body).hex()}\n want {pair.reply.hex()}"
        rep = rm.parse_reply(body)
        st, err, tid, ln = await env.ini.response()
        data = await env.ini.rd_data() if ln else b""
        assert (st, err, tid, data) == (0, 0, c.tid, rep.data), pair.name
    assert env.ram.read(ev.A4_MEM_BASE % OMAP_MEM, 32) == ev.A4_DATA0 + ev.A4_DATA1
    assert env.omap_ind == [(0, 1)] * 4, env.omap_ind
    await env.quiesce()


@cocotb.test()
async def a4_omap_initiator_to_node(dut):
    """omap_core sends the Annex A.4 commands to rmap_node; both packets of
    every pair equal the standard's bytes."""
    env = Env(dut)
    await env.start()
    dut.cfg_key.value = ev.A4_KEY
    a4_preload(env.mem.write)
    for pair in ev.A4_PAIRS:
        c = rm.parse_command(pair.command, pair.target_path)
        env.to_node.strip.append(len(pair.target_path))
        env.to_omap.strip.append(pair.reply_path_len)
        await env.oini.request(c)
        prefix, body, end = await env.to_node.cmd(pair.name)
        assert (prefix + body, end) == (pair.target_path + pair.command, EOP), \
            f"{pair.name}\n got  {(prefix + body).hex()}\n want {(pair.target_path + pair.command).hex()}"
        prefix, body, end = await env.to_omap.rep(pair.name)
        assert prefix + body == pair.reply and end == EOP, \
            f"{pair.name}\n got  {(prefix + body).hex()}\n want {pair.reply.hex()}"
        rep = rm.parse_reply(body)
        tid, instr, status, ln, error, data, tlast_ok = await env.oini.conf(pair.name)
        assert (tid, instr, status, error, data, tlast_ok) == \
            (c.tid, rep.instr, 0, 0, rep.data, True), pair.name
        assert ln == (rep.length or 0), pair.name
    assert env.node_done == [0] * 4, env.node_done
    await env.quiesce()


# ---------------------------------------------------------------------------
# Random traffic
# ---------------------------------------------------------------------------

def random_command(rng: random.Random, n: int, to_omap: bool) -> Command:
    """A random command for the omap_core target (to_omap) or the rmap_node
    target, kept to what both cores' documentation allows (the differences
    are in the `choices` test)."""
    cfg = OMAP_CFG if to_omap else NODE_CFG
    code = rng.choice([rm.CMD_READ_INC, rm.CMD_READ_SINGLE, rm.CMD_RMW_INC,
                       *(W | f for f in range(8))])
    inc = bool(code & I) or code == rm.CMD_RMW_INC
    if code == rm.CMD_RMW_INC:
        length = rng.choice([0, 2, 4, 6, 8])
    elif code & W and code & V:
        length = rng.choice([0, 1, 2, 4, 5, 8, 12, 64, 200, 256]) if to_omap else \
            rng.choice([0, 1, 2, 3, 4, 7, 8, 8, 9, 16])
    else:
        length = rng.choice([0, 1, 2, 3, 4, 5, 8, 15, 16, 17, 100, 255, 256, 257, 1024])
    nbytes = length // 2 if code == rm.CMD_RMW_INC else length
    if not inc and to_omap:
        # omap_core: single-address accesses are word-aligned, whole words.
        length = nbytes = (length + 3) // 4 * 4
    span = OMAP_MEM if to_omap else 1 << 20
    addr = rng.randrange(span - max(nbytes, 4))
    if not inc and to_omap:
        addr &= ~3
    tla, key = cfg.tla, cfg.key
    fault = rng.random()
    if fault < 0.05:
        key ^= rng.randrange(1, 256)
    elif fault < 0.10:
        tla = rng.choice([t for t in range(0x20, 0xFF) if t != cfg.tla])
    data = bytes(rng.randrange(256) for _ in range(length)) if rm.carries_data(code) else b""
    ra_len = rng.choice([0, 0, 1, 2, 3, 4, 5, 8, 9, 12])
    reply_addr = bytes(rng.choice([0x00, rng.randrange(1, 0x20)]) for _ in range(ra_len))
    path = bytes(rng.randrange(1, 0x20) for _ in range(rng.choice([0, 0, 1, 3, 8])))
    return Command(code=code, addr=addr, length=length, data=data, tla=tla, key=key,
                   ila=rng.randrange(0x20, 0xFF), tid=(0x4000 * to_omap + n) & 0xFFFF,
                   reply_addr=reply_addr, path=path)


async def node_to_omap(env, rng, shadow: Memory, n: int, c: Command | None = None):
    """One command from rmap_node's initiator to omap_core's target."""
    c = c or random_command(rng, n, True)
    name = f"node->omap #{n} code={c.code:04b} len={c.length} addr={c.addr:#x}"
    res = TargetModel(OMAP_CFG, shadow).execute(c.build()[len(c.path):], EOP)
    ind0 = len(env.omap_ind)
    await env.ini.issue(c)
    prefix, body, end = await env.to_omap.cmd(name)
    assert (prefix, body, end) == (c.path, c.build()[len(c.path):], EOP), name
    if res.reply is not None:
        want_prefix, want = split_reply(c, res.reply)
        prefix, body, end = await env.to_node.rep(name)
        assert (prefix, end) == (want_prefix, EOP), f"{name}: reply prefix {prefix.hex()}"
        assert body == want, f"{name}\n got  {body.hex()}\n want {want.hex()}"
    st, err, tid, ln = await env.ini.response()
    data = await env.ini.rd_data() if ln else b""
    rep = rm.parse_reply(want) if res.reply is not None else None
    assert (st, err, tid) == ((res.status if rep else 0), 0, c.tid), \
        f"{name}: status {st} err {err:#x}"
    assert data == (rep.data if rep else b""), f"{name}: read data"
    await wait_for(env.clk, lambda: len(env.omap_ind) > ind0, f"{name}: omap indication")
    assert env.omap_ind[ind0:] == [(res.status, int(res.reply is not None))], \
        f"{name}: omap indication {env.omap_ind[ind0:]}"
    env.check_omap_mem(shadow, name)


async def omap_to_node(env, rng, shadow: Memory, n: int, c: Command | None = None):
    """One command from omap_core's initiator to rmap_node's target."""
    c = c or random_command(rng, n, False)
    name = f"omap->node #{n} code={c.code:04b} len={c.length} addr={c.addr:#x}"
    res = TargetModel(NODE_CFG, shadow).execute(c.build()[len(c.path):], EOP)
    done0 = len(env.node_done)
    await env.oini.request(c)
    prefix, body, end = await env.to_node.cmd(name)
    assert (prefix, end) == (c.path, EOP), f"{name}: target address {prefix.hex()}"
    assert body == c.build()[len(c.path):], \
        f"{name}: omap command\n got  {body.hex()}\n want {c.build()[len(c.path):].hex()}"
    if res.reply is not None:
        want_prefix, want = split_reply(c, res.reply)
        prefix, body, end = await env.to_omap.rep(name)
        assert (prefix, end) == (want_prefix, EOP), f"{name}: reply prefix {prefix.hex()}"
        assert body == want, f"{name}\n got  {body.hex()}\n want {want.hex()}"
        rep = rm.parse_reply(want)
        tid, instr, status, ln, error, data, tlast_ok = await env.oini.conf(name)
        assert (tid, instr, status, error) == (c.tid, rep.instr, res.status, 0), \
            f"{name}: omap confirmation {(tid, instr, status, error)}"
        assert (data, tlast_ok, ln) == (rep.data, True, rep.length or 0), f"{name}: read data"
    await wait_for(env.clk, lambda: len(env.node_done) > done0, f"{name}: stat_done")
    assert env.node_done[done0:] == [res.status], f"{name}: stat_done {env.node_done[done0:]}"
    assert env.mem.data == shadow.data, f"{name}: rmap_node memory"


@cocotb.test()
async def random_node_initiator_to_omap(dut):
    """rmap_node's initiator against omap_core's target, checked against
    rmap_model."""
    env = Env(dut, stall=0.2, seed=7)
    await env.start()
    rng = random.Random(70)
    shadow = env.fill_omap(rng)
    for n in range(200):
        await node_to_omap(env, rng, shadow, n)
    await env.quiesce()
    assert env.node_unexpected == [], env.node_unexpected


@cocotb.test()
async def random_omap_initiator_to_node(dut):
    """omap_core's initiator against rmap_node's target, checked against
    rmap_model."""
    env = Env(dut, stall=0.2, seed=9)
    await env.start()
    rng = random.Random(90)
    shadow = Memory()
    for n in range(200):
        await omap_to_node(env, rng, shadow, n)
    await env.quiesce()
    assert env.node_unexpected == [], env.node_unexpected
    check_bursts_used(dut, env.axil)


async def omap_batch_to_node(env, rng, shadow: Memory, n0: int, k: int):
    """k commands from omap_core's initiator issued back to back (several
    outstanding), then checked in order."""
    cmds = [random_command(rng, n0 + i, False) for i in range(k)]
    model = TargetModel(NODE_CFG, shadow)
    results = [model.execute(c.build()[len(c.path):], EOP) for c in cmds]
    done0 = len(env.node_done)
    for c in cmds:
        await env.oini.request(c)
    for i, (c, res) in enumerate(zip(cmds, results)):
        name = f"omap->node batch #{n0 + i} code={c.code:04b} len={c.length}"
        prefix, body, end = await env.to_node.cmd(name)
        assert (prefix, body, end) == (c.path, c.build()[len(c.path):], EOP), name
        if res.reply is not None:
            want_prefix, want = split_reply(c, res.reply)
            prefix, body, end = await env.to_omap.rep(name)
            assert (prefix, body, end) == (want_prefix, want, EOP), name
            rep = rm.parse_reply(want)
            tid, instr, status, ln, error, data, tlast_ok = await env.oini.conf(name)
            assert (tid, instr, status, error, data, tlast_ok) == \
                (c.tid, rep.instr, res.status, 0, rep.data, True), f"{name}: confirmation"
    await wait_for(env.clk, lambda: len(env.node_done) >= done0 + k, "stat_done")
    assert env.node_done[done0:] == [r.status for r in results], env.node_done[done0:]
    assert env.mem.data == shadow.data, "rmap_node memory"


@cocotb.test()
async def concurrent(dut):
    """Both directions at once under back-pressure, omap_core's initiator
    with up to four commands outstanding."""
    env = Env(dut, stall=0.3, seed=11)
    await env.start()
    rng_n, rng_o = random.Random(110), random.Random(111)
    omap_shadow = env.fill_omap(rng_n)
    node_shadow = Memory()

    async def node_side():
        for n in range(120):
            await node_to_omap(env, rng_n, omap_shadow, n)

    async def omap_side():
        n = 0
        while n < 120:
            k = rng_o.choice([1, 2, 3, 4])
            await omap_batch_to_node(env, rng_o, node_shadow, n, k)
            n += k

    a, b = cocotb.start_soon(node_side()), cocotb.start_soon(omap_side())
    await a
    await b
    await env.quiesce()
    assert env.node_unexpected == [], env.node_unexpected


# ---------------------------------------------------------------------------
# Documented differences
# ---------------------------------------------------------------------------

# (name, command fields, omap_core status). rmap_node's status, and every
# reply's bytes, come from rmap_model; omap_core's replies are its error
# replies (read format with no data for read and RMW codes, write format for
# write codes) except where noted in choices().
CHOICES = [
    # Verify buffer: omap_core 256 bytes (BufferBytes_g), rmap_node 8.
    ("verified write of 200 bytes", dict(code=W | V | R | I, addr=0x100, length=200), 0),
    ("verified write of 257 bytes", dict(code=W | V | R | I, addr=0x100, length=257), 9),
    # omap_core: single-address accesses must be word-aligned whole words;
    # rmap_node walks the byte lanes of the word.
    ("single-address write, unaligned", dict(code=W | R, addr=0x102, length=4), 10),
    ("single-address write, 3 bytes", dict(code=W | R, addr=0x100, length=3), 10),
    ("single-address read, unaligned", dict(code=rm.CMD_READ_SINGLE, addr=0x101, length=4), 10),
    ("single-address read, 6 bytes", dict(code=rm.CMD_READ_SINGLE, addr=0x100, length=6), 10),
    # Both: 32-bit memory address, extended address must be 0.
    ("extended address 0x01", dict(code=rm.CMD_READ_INC, addr=0x100, length=4, ext=1), 10),
    ("RMW of 3 bytes", dict(code=rm.CMD_RMW_INC, addr=0x100, length=3), 11),
    ("RMW of 10 bytes", dict(code=rm.CMD_RMW_INC, addr=0x100, length=10), 11),
    # Both status 2; the reply formats differ (see choices()).
    ("invalid command code 0b0110", dict(code=0b0110, addr=0x100, length=4), 2),
    # Both check the logical address before the key.
    ("wrong key and logical address", dict(code=rm.CMD_READ_INC, addr=0x100, length=4,
                                           tla=0x42, key=0x99), 12),
]


def write_format_reply(c: Command, status: int) -> bytes:
    h = bytes([c.ila, rm.PROTOCOL_ID, c.instr & 0x3F, status, c.tla, c.tid >> 8, c.tid & 0xFF])
    return h + bytes([rm.crc8(h)])


@cocotb.test()
async def choices(dut):
    """Directed commands where the cores' documented choices differ: each
    target behaves as its own documentation says, and each initiator
    handles the other's reply."""
    env = Env(dut, seed=13)
    await env.start()
    rng = random.Random(130)
    omap_shadow = env.fill_omap(rng)
    node_shadow = Memory()
    for n, (name, f, omap_status) in enumerate(CHOICES):
        invalid = f["code"] not in rm.VALID_CODES
        for to_omap in (True, False):
            cfg = OMAP_CFG if to_omap else NODE_CFG
            fields = dict(tla=cfg.tla, key=cfg.key, ila=0x67, tid=0x7000 + 2 * n + to_omap)
            fields.update(f)
            data = bytes(rng.randrange(256) for _ in range(fields["length"])) \
                if rm.carries_data(fields["code"]) else b""
            c = Command(data=data, **fields)
            body_in = c.build()
            if to_omap:
                what = f"{name} (to omap_core)"
                if omap_status == 0:
                    want = TargetModel(OMAP_CFG, omap_shadow).execute(body_in, EOP).reply
                elif invalid or c.code & W:
                    # omap_core answers an invalid code in the write format;
                    # rmap_node follows the write bit (read format here).
                    want = write_format_reply(c, omap_status)
                else:
                    want = rm.build_reply(c, omap_status)
                ind0, unexp0 = len(env.omap_ind), len(env.node_unexpected)
                await env.ini.issue(c)
                assert (await env.to_omap.cmd(what))[1] == body_in, what
                assert (await env.to_node.rep(what))[1:] == (want, EOP), what
                st, err, tid, ln = await env.ini.response()
                if invalid:
                    # rmap_node's initiator expects a read reply for this
                    # instruction: the 8-byte reply is an incomplete header,
                    # discarded, and the command times out.
                    assert (st, err, ln) == (0, 1, 0), (what, st, err)
                    assert env.node_unexpected[unexp0:] == [rm.INI_DROP_HDR_EOP], what
                else:
                    assert (st, err, tid, ln) == (omap_status, 0, c.tid, 0), (what, st, err)
                await wait_for(env.clk, lambda: len(env.omap_ind) > ind0, what)
                assert env.omap_ind[ind0:] == [(omap_status, 1)], (what, env.omap_ind[ind0:])
            else:
                what = f"{name} (to rmap_node)"
                res = TargetModel(NODE_CFG, node_shadow).execute(body_in, EOP)
                done0 = len(env.node_done)
                await env.oini.request(c)
                assert (await env.to_node.cmd(what))[1] == body_in, what
                assert (await env.to_omap.rep(what))[1:] == (res.reply, EOP), what
                rep = rm.parse_reply(res.reply)
                tid, instr, status, ln, error, rdata, tlast_ok = \
                    await env.oini.conf(what, cycles=4 * DEADLINE)
                if invalid:
                    # omap_core's initiator does not take the read-format
                    # reply to this instruction; the command times out.
                    assert (tid, error) == (c.tid, 2), (what, tid, error)
                else:
                    assert (tid, instr, status, error, rdata, tlast_ok) == \
                        (c.tid, rep.instr, res.status, 0, rep.data, True), what
                await wait_for(env.clk, lambda: len(env.node_done) > done0, what)
                assert env.node_done[done0:] == [res.status], (what, env.node_done[done0:])
    await env.quiesce()


# ---------------------------------------------------------------------------
# Faults
# ---------------------------------------------------------------------------

def flip(i: int):
    def f(body, end):
        b = bytearray(body)
        b[i] ^= 0x01
        return bytes(b), end
    return f


def cut(n: int, end2: str):
    return lambda body, end: (body[:n], end2)


def extra(tail: bytes):
    return lambda body, end: (body + tail, end)


def end_as(end2: str):
    return lambda body, end: (body, end2)


HDR = 16  # command header length without a reply address
# Link faults on the command: (name, command fields, fault). Both targets
# must answer as rmap_model says (the statuses and discards of the standard).
LINK_CMD_FAULTS = [
    ("header CRC error", dict(code=rm.CMD_READ_INC, length=8), flip(9)),
    ("data CRC error, verified write", dict(code=W | V | R | I, length=8), flip(HDR + 3)),
    ("data CRC error, write", dict(code=W | R | I, length=40), flip(HDR + 5)),
    ("data CRC error, RMW", dict(code=rm.CMD_RMW_INC, length=4), flip(HDR)),
    ("early EOP in data", dict(code=W | R | I, length=40), cut(HDR + 20, EOP)),
    ("EEP in data, verified write", dict(code=W | V | R | I, length=8), cut(HDR + 4, rm.EEP)),
    ("EEP in data, write", dict(code=W | R | I, length=40), cut(HDR + 21, rm.EEP)),
    ("EEP after header", dict(code=W | R | I, length=8), cut(HDR, rm.EEP)),
    ("too much data", dict(code=W | V | R | I, length=8), extra(b"\x55")),
    ("data in read command", dict(code=rm.CMD_READ_INC, length=8), extra(b"\x00")),
    ("header cut by EOP", dict(code=rm.CMD_READ_INC, length=8), cut(10, EOP)),
    ("header cut by EEP", dict(code=rm.CMD_READ_INC, length=8), cut(10, rm.EEP)),
]
# Link faults on the reply: each initiator must handle what arrives.
LINK_REP_FAULTS = [
    ("reply header CRC error", dict(code=rm.CMD_READ_INC, length=8), flip(5)),
    ("reply data CRC error", dict(code=rm.CMD_READ_INC, length=8), flip(12 + 2)),
    ("reply cut by EEP in data", dict(code=rm.CMD_READ_INC, length=8), cut(12 + 3, rm.EEP)),
    ("reply cut by EOP in data", dict(code=rm.CMD_READ_INC, length=8), cut(12 + 3, EOP)),
    ("reply without data CRC", dict(code=rm.CMD_READ_INC, length=8), cut(12 + 8, EOP)),
    ("characters after data CRC", dict(code=rm.CMD_READ_INC, length=8), extra(b"\x00")),
    ("read reply ended by EEP", dict(code=rm.CMD_READ_INC, length=8), end_as(rm.EEP)),
    ("write reply header CRC error", dict(code=W | R | I, length=8), flip(5)),
    ("write reply ended by EEP", dict(code=W | R | I, length=8), end_as(rm.EEP)),
    ("RMW reply data CRC error", dict(code=rm.CMD_RMW_INC, length=8), flip(12 + 1)),
]
# Memory errors: (name, command fields, error words from the base, write-only).
MEM_FAULTS = [
    ("write error, 2nd word", dict(code=W | R | I, length=16), [4], False),
    ("verified write error", dict(code=W | V | R | I, length=8), [4], False),
    ("read error, 1st word", dict(code=rm.CMD_READ_INC, length=16), [0], False),
    ("read error, 3rd word", dict(code=rm.CMD_READ_INC, length=16), [8], False),
    ("single-address read error", dict(code=rm.CMD_READ_SINGLE, length=8), [0], False),
    ("RMW read error", dict(code=rm.CMD_RMW_INC, length=8), [0], False),
    ("RMW write error", dict(code=rm.CMD_RMW_INC, length=8), [0], True),
]
FAULT_BASE = 0x200


def omap_mem_error_reply(c: Command, mem: Memory, words: set, write_only: bool) -> bytes | None:
    """omap_core's reply to a memory error (its user guide and target
    specification): writes end with status 1; a read reply is streamed, so
    it carries status 0 and the full Data Length, the data of failed words
    as 0x00, and ends with an EEP (5.4.3.10c option 1); an RMW reply has
    status 1 and Data Length n, with the data read and its Data CRC when
    only the write failed, else no data and a Data CRC of 0x00 (5.5.3.11c
    option 2, Data Length as in its note)."""
    if c.code & W:
        return None                    # as rmap_model: status 1 write reply
    rmw = c.code == rm.CMD_RMW_INC
    n = c.length // 2 if rmw else c.length
    addrs = rm.byte_addresses(c.addr, n, bool(c.code & I))
    data = bytes(0 if (a & ~3) in words and not write_only else mem.read(a) for a in addrs)
    h = bytes([c.ila, rm.PROTOCOL_ID, c.instr & 0x3F, 1 if rmw else 0, c.tla,
               c.tid >> 8, c.tid & 0xFF, 0]) + n.to_bytes(3, "big")
    h += bytes([rm.crc8(h)])
    if not rmw:
        return h + data                # then EEP
    if write_only:
        return h + data + bytes([rm.crc8(data)])
    return h + b"\x00"


def node_initiator_sees(body: bytes, end: str) -> tuple:
    """rmap_node's initiator response to a delivered reply (spec, Transaction
    flow and rsp_err): None for a discarded header, else (status, rsp_err,
    rsp_len, m_rd data)."""
    write_reply = bool(body[2] & 0x20)
    hlen = 8 if write_reply else 12
    if len(body) < hlen or rm.crc8(body[:hlen]) != 0:
        return None
    if write_reply:
        return body[3], 4 if end == rm.EEP or len(body) != 8 else 0, 0, b""
    n = int.from_bytes(body[8:11], "big")
    rest = body[12:]
    data = rest[:n].ljust(n, b"\x00")
    if end == rm.EEP or len(rest) < n + 1:
        err = 4
    elif rm.crc8(rest[:n + 1]) != 0:
        err = 2
    elif len(rest) > n + 1:
        err = 8
    else:
        err = 0
    return body[3], err, n, data


def omap_initiator_sees(body: bytes, end: str) -> tuple:
    """omap_core's confirmation of a delivered reply (user guide 4.5): None
    for a discarded header (timeout follows), else (status, Data Length,
    error: 1 for a bad Data CRC, a missing one, extra characters or an EEP)."""
    write_reply = bool(body[2] & 0x20)
    hlen = 8 if write_reply else 12
    if len(body) < hlen or rm.crc8(body[:hlen]) != 0:
        return None
    if write_reply:
        return body[3], 0, int(end == rm.EEP or len(body) != 8)
    n = int.from_bytes(body[8:11], "big")
    rest = body[12:]
    bad = end == rm.EEP or len(rest) != n + 1 or rm.crc8(rest) != 0
    return body[3], n, int(bad)


async def fault_case(env, to_omap: bool, name: str, c: Command, shadow: Memory,
                     cmd_fault=None, rep_fault=None, err_words=(), write_only=False):
    """One command through a fault, checked on both sides."""
    what = f"{name} ({'to omap_core' if to_omap else 'to rmap_node'})"
    cfg = OMAP_CFG if to_omap else NODE_CFG
    sent, end = cmd_fault(c.build(), EOP) if cmd_fault else (c.build(), EOP)
    words = {FAULT_BASE + w for w in err_words}
    mem = Memory(dict(shadow.data))
    (mem.write_error_words if write_only else mem.error_words).update(words)
    res = TargetModel(cfg, mem).execute(sent, end)
    want_reply, want_end = (res.reply, rm.EEP if res.reply_eep else EOP)
    if to_omap and words and not c.code & W:
        want_reply, want_end = omap_mem_error_reply(c, shadow, words, write_only), \
            EOP if c.code == rm.CMD_RMW_INC else rm.EEP
    tgt_link, ini_link = (env.to_omap, env.to_node) if to_omap else (env.to_node, env.to_omap)
    if cmd_fault:
        tgt_link.faults["cmd"].append(cmd_fault)
    if rep_fault:
        ini_link.faults["rep"].append(rep_fault)
    delivered = None
    if want_reply is not None:
        delivered = rep_fault(want_reply, want_end) if rep_fault else (want_reply, want_end)

    if to_omap:
        (env.omap_werr_words if write_only else env.omap_err_words).update(words)
        ind0, unexp0 = len(env.omap_ind), len(env.node_unexpected)
        await env.ini.issue(c)
        assert (await env.to_omap.cmd(what))[1] == c.build(), what
        if want_reply is not None:
            assert (await env.to_node.rep(what))[1:] == (want_reply, want_end), what
        st, err, tid, ln = await env.ini.response()
        data = await env.ini.rd_data() if ln else b""
        seen = node_initiator_sees(*delivered) if delivered else None
        if seen is None:
            assert (st, err, ln) == (0, 1, 0), f"{what}: response {(st, err, ln)}"
            cause = [rm.INI_DROP_HDR_CRC] if delivered else []
        else:
            assert (st, err, ln, data) == seen, f"{what}: response {(st, err, ln, data.hex())}"
            cause = []
        assert env.node_unexpected[unexp0:] == cause, (what, env.node_unexpected[unexp0:])
        await ClockCycles(env.clk, 50)
        if res.status is not None:
            want_ind = [(1 if words else res.status, int(want_reply is not None))]
        else:
            # a header that arrived intact is indicated, without a reply
            want_ind = [(rm.ST_EEP, 0)] if res.drop_cause == rm.TGT_DROP_EEP_POST else []
        assert env.omap_ind[ind0:] == want_ind, (what, env.omap_ind[ind0:])
        env.omap_err_words.clear()
        env.omap_werr_words.clear()
        got = env.ram.read(0, OMAP_MEM)
        streamed = bool(c.code & W) and not c.code & V and (cmd_fault or words)
        lo, hi = (FAULT_BASE, FAULT_BASE + c.length) if streamed else (0, 0)
        for a in range(OMAP_MEM):
            if not lo <= a < hi and got[a] != mem.read(a):
                raise AssertionError(f"{what}: omap memory differs at {a:#06x}")
        shadow.data = dict(enumerate(got))
    else:
        (env.mem.write_error_words if write_only else env.mem.error_words).update(words)
        done0, drop0 = len(env.node_done), len(env.node_drops)
        await env.oini.request(c)
        assert (await env.to_node.cmd(what))[1] == c.build(), what
        if want_reply is not None:
            assert (await env.to_omap.rep(what))[1:] == (want_reply, want_end), what
        tid, instr, status, ln, error, rdata, tlast_ok = \
            await env.oini.conf(what, cycles=4 * DEADLINE)
        seen = omap_initiator_sees(*delivered) if delivered else None
        if seen is None:
            assert (tid, error) == (c.tid, 2), f"{what}: confirmation {(tid, error)}"
        else:
            assert (tid, status, ln, error) == (c.tid, *seen), \
                f"{what}: confirmation {(status, ln, error)}"
            assert rdata == (want_reply[12:12 + ln] if ln and not error else b""), what
        drained = await env.oini.drain()
        if delivered and seen and seen[2]:
            # data of a reply confirmed with an error: what had arrived
            assert delivered[0][12:12 + ln].startswith(drained), (what, drained.hex())
        else:
            assert drained == b"", (what, drained.hex())
        await ClockCycles(env.clk, 50)
        assert env.node_done[done0:] == ([] if res.status is None else [res.status]), \
            (what, env.node_done[done0:])
        assert env.node_drops[drop0:] == ([res.drop_cause] if res.status is None else []), \
            (what, env.node_drops[drop0:])
        env.node_drops[drop0:] = []
        env.mem.error_words.clear()
        env.mem.write_error_words.clear()
        mem.error_words.clear()
        mem.write_error_words.clear()
        assert env.mem.data == mem.data, f"{what}: rmap_node memory"
        shadow.data = dict(env.mem.data)


@cocotb.test()
async def faults(dut):
    """Link faults on commands and replies, and memory errors, in both
    directions: each target answers as its documentation and the standard
    say, and each initiator handles what arrives."""
    env = Env(dut, seed=17)
    await env.start()
    rng = random.Random(170)
    omap_shadow = env.fill_omap(rng)
    node_shadow = Memory()
    tid = 0x6000
    groups = [("cmd", LINK_CMD_FAULTS), ("rep", LINK_REP_FAULTS), ("mem", MEM_FAULTS)]
    for kind, cases in groups:
        for case in cases:
            name, f = case[0], case[1]
            for to_omap in (True, False):
                cfg = OMAP_CFG if to_omap else NODE_CFG
                data = bytes(rng.randrange(256) for _ in range(f["length"])) \
                    if rm.carries_data(f["code"]) else b""
                tid += 1
                c = Command(code=f["code"], addr=FAULT_BASE, length=f["length"], data=data,
                            tla=cfg.tla, key=cfg.key, ila=0x67, tid=tid)
                if kind == "mem":
                    kw = {"err_words": case[2], "write_only": case[3]}
                else:
                    kw = {f"{kind}_fault": case[2]}
                await fault_case(env, to_omap, name, c,
                                 omap_shadow if to_omap else node_shadow, **kw)
    await env.quiesce()
