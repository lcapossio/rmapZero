# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
"""Build the interoperability corpus tests/interop/gen740_corpus.json.

Every packet in the corpus is built by gen740/spw_rmap
(third_party/gen740_spw_rmap, MIT), an RMAP implementation written
independently of this repository, through tests/interop/gen740_shim.cc.
cocotb_rmap_interop.py replays the corpus against rtl/rmap_node.v:

- target cases: gen740 commands into the target; the reply must equal the
  reply gen740 builds for the same command, byte for byte (error read
  replies: see deviation 1).
- initiator cases: the initiator, given the same parameters, must send the
  command gen740 builds; gen740's reply is fed back and the response checked.

Nothing from rmap_model.py is used to build packets. What this file decides
itself is the expected status (from the standard's rules and this core's
documented choices: TLA, key, VERIFY_BYTES, ADDR_WIDTH) and the memory
contents, which gen740 does not model.

gen740 deviates from ECSS-E-ST-50-52C in two places, and the corpus works
around both:

1. A read reply with a non-zero status is built (and parsed) as 8 bytes:
   no reserved byte, Data Length, data or Data CRC. 5.4.2.2a (Figure 5-9)
   gives one read reply format. For target cases the expected reply is
   gen740's first 7 bytes completed to that format (reserved byte, Data
   Length 0, both CRCs from gen740's CRC routine), marked "assembled";
   initiator cases feed the 8-byte reply and expect it to be discarded as
   an incomplete header.
2. Its packet builders refuse SpaceWire address bytes of 0x20 and above in
   the target and reply SpaceWire addresses, although 5.1.1b and 5.1.6f
   provide for regional addressing there, and the note to
   ECSS-E-ST-50-51C 5.2.1a for logical addresses (as in the Annex A.4 examples). Reply SpaceWire
   addresses are therefore prepended here, and target paths use path bytes
   0x01..0x1F.

Needs a C++23 compiler ($CXX, else g++). Run through `python build.py
interop` (on Windows it falls back to WSL). The output is deterministic.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
GEN740 = ROOT / "third_party" / "gen740_spw_rmap"
GEN740_SOURCES = ["crc.cc", "debug.cc", "error_code.cc", "packet_builder.cc",
                  "packet_parser.cc"]
SHIM = HERE / "gen740_shim.cc"
CORPUS = HERE / "gen740_corpus.json"
OUT = ROOT / "build" / "interop"

# Configuration of the node under test (cocotb_rmap_interop.py applies it).
TLA = 0xFE
KEY = 0x33
VERIFY_BYTES = 8
ADDR_WIDTH = 40

READ_SINGLE, READ_INC = 0b0010, 0b0011
WRITE, VERIFY, REPLY, INC = 0b1000, 0b0100, 0b0010, 0b0001

LENGTHS = [0, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 255, 256, 257, 1024]
# Status codes of the write replies fed to the initiator (5.6, Table 5-6):
# every defined code, in turn.
WRITE_STATUSES = [0, 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12]
# Random cases, plus the directed ones in target_cases / initiator_cases.
N_TARGET, N_INITIATOR = 160, 120
TARGET_CASES, INITIATOR_CASES = N_TARGET + 3, N_INITIATOR + 1
BIG = 65541        # a length above 16 bits


def logical_address(rng: random.Random) -> int:
    """A logical address, 32 to 254 (SpaceWire, ECSS-E-ST-50-12C; 255 is
    reserved). gen740's parser also takes leading bytes below 0x20 as a
    path address."""
    return rng.randrange(0x20, 0xFF)


def gen740_commit() -> str:
    """The pinned gen740 commit, refusing a checkout that differs from it."""
    git = ["git", "-C", str(GEN740)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()
    pin = subprocess.run(["git", "ls-files", "-s", "third_party/gen740_spw_rmap"], cwd=ROOT,
                         check=True, capture_output=True, text=True).stdout.split()
    dirty = subprocess.run([*git, "status", "--porcelain"], check=True, capture_output=True,
                           text=True).stdout.strip()
    if not pin or head != pin[1] or dirty:
        raise SystemExit("ERROR: third_party/gen740_spw_rmap is not clean at its pinned "
                         "commit; run `git submodule update --init` (and revert local edits)")
    return head


def inputs_digest(commit: str) -> str:
    """Digest of everything the corpus depends on; the regression checks it."""
    h = hashlib.sha256(commit.encode())
    for f in (Path(__file__).resolve(), SHIM):
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def build_shim() -> Path:
    if not (GEN740 / "src" / "packet_builder.cc").exists():
        raise SystemExit("ERROR: third_party/gen740_spw_rmap is missing; run "
                         "`git submodule update --init`")
    OUT.mkdir(parents=True, exist_ok=True)
    exe = OUT / "gen740_shim"
    cmd = [os.environ.get("CXX") or "g++", "-std=c++23", "-O2", "-Wall", "-Wextra",
           "-Werror", f"-I{GEN740 / 'include'}", str(SHIM),
           *(str(GEN740 / "src" / s) for s in GEN740_SOURCES), "-o", str(exe)]
    print("+ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)
    return exe


class Shim:
    def __init__(self, exe: Path):
        self.p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True)

    def ask(self, *fields) -> str:
        self.p.stdin.write(" ".join(str(f) for f in fields) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline().strip()
        assert line, "gen740 shim exited"
        return line

    def build(self, *fields) -> bytes:
        r = self.ask(*fields)
        assert not r.startswith("ERR"), f"gen740 refused {fields[:10]}: {r}"
        return bytes.fromhex(r) if r != "-" else b""

    def parse(self, pkt: bytes) -> list[str]:
        r = self.ask("P", pkt.hex())
        assert r.startswith("OK"), f"gen740 does not parse its own packet {pkt.hex()}: {r}"
        return r.split()[1:]

    def crc(self, data: bytes) -> int:
        return int(self.ask("C", hx(data)), 16)

    def close(self):
        self.p.stdin.close()
        self.p.wait()


def hx(b: bytes) -> str:
    return b.hex() or "-"


def byte_addresses(base: int, n: int, inc: bool) -> list[int]:
    """This core's address mapping: incrementing walks
    bytes; single-address keeps the word and walks its byte lanes (spec, Memory mapping)."""
    return [base + i if inc else (base & ~3) | ((base + i) & 3) for i in range(n)]


def runs(addr_bytes: dict[int, int]) -> list[list]:
    """{address: byte} as [[start, hex], ...] of consecutive runs."""
    out, start, buf = [], None, bytearray()
    for a in sorted(addr_bytes):
        if start is not None and a == start + len(buf):
            buf.append(addr_bytes[a])
            continue
        if start is not None:
            out.append([start, buf.hex()])
        start, buf = a, bytearray([addr_bytes[a]])
    if start is not None:
        out.append([start, buf.hex()])
    return out


def reply_address(rng: random.Random) -> bytes:
    """0..12 bytes, with leading zeros, all-zero fields and logical
    addresses mixed in (5.1.6, Table 5-3)."""
    n = rng.choice([0, 0, 1, 2, 3, 4, 5, 7, 8, 9, 12])
    style = rng.random()
    if style < 0.15:
        return bytes(n)
    ra = bytes(rng.choice([0x00, rng.randrange(1, 0x20), rng.randrange(256)])
               for _ in range(n))
    if n and style < 0.4:
        ra = bytes(rng.randrange(1, 3)) + ra[1:]
    return ra[:12]


def random_code(rng: random.Random, kind: str) -> int:
    if kind == "read_inc":
        return READ_INC
    if kind == "read_single":
        return READ_SINGLE
    return WRITE | rng.choice([0, VERIFY]) | rng.choice([0, REPLY]) | rng.choice([0, INC])


def target_case(shim: Shim, rng: random.Random, name: str, code: int, length: int,
                full: int | None = None) -> dict:
    """One gen740 command for this target, with the expected reply and
    memory. full: 40-bit address (else random, with a random fault)."""
    inc = bool(code & INC)
    verify = bool(code & VERIFY)
    tla, key, status = TLA, KEY, 0
    fault = rng.random() if full is None else 1.0
    if fault < 0.08:
        key = rng.choice([k for k in range(256) if k != KEY])
        status = 3                                     # invalid key
    elif fault < 0.14:
        tla = rng.choice([t for t in range(0x20, 0xFF) if t != TLA])
        status = 12                                    # invalid target logical address
    elif verify and length > VERIFY_BYTES:
        status = 9                                     # verify buffer overrun
    ra = reply_address(rng)
    ila = logical_address(rng)
    tid = rng.choice([0x0000, 0xFFFF, rng.randrange(0x10000)])
    if full is None:
        full = rng.randrange(1 << ADDR_WIDTH)
        if inc and full + length > 1 << ADDR_WIDTH:
            full -= length
    ext, addr = full >> 32, full & 0xFFFFFFFF
    data = bytes(rng.randrange(256) for _ in range(length))
    if code & WRITE:
        pkt = shim.build("W", "-", f"{tla:x}", hx(ra), f"{ila:x}", f"{tid:x}", f"{key:x}",
                         f"{ext:x}", f"{addr:x}", int(inc), int(bool(code & REPLY)),
                         int(verify), hx(data))
    else:
        pkt = shim.build("R", "-", f"{tla:x}", hx(ra), f"{ila:x}", f"{tid:x}", f"{key:x}",
                         f"{ext:x}", f"{addr:x}", f"{length:x}", int(inc))
    f = shim.parse(pkt)
    rpath = bytes.fromhex(f[2]) if f[2] != "-" else b""   # Reply SpaceWire Address
    ral = pkt[2] & 3
    case = {"name": f"{name} code={code:04b} len={length} status={status}",
            "command": pkt.hex(), "status": status, "preload": [], "memory": [],
            "write_seq": None,
            "reply": None, "assembled": False}
    addrs = byte_addresses(full, length, inc)
    if code & WRITE:
        if status == 0:
            case["memory"] = runs(dict(zip(addrs, data)))
            if not inc:
                # Every byte of a single-address write reaches memory, in order.
                case["write_seq"] = [[a, b] for a, b in zip(addrs, data)]
        if code & REPLY:
            rep = shim.build("WR", "-", f"{ila:x}", f"{tla:x}", f"{tid:x}", f"{status:x}",
                             ral, int(inc), int(verify))
            shim.parse(rep)
            case["reply"] = (rpath + rep).hex()
    else:
        mem = {}
        for a in addrs:
            mem.setdefault(a, rng.randrange(256))
        case["preload"] = runs(mem)
        rdata = bytes(mem[a] for a in addrs) if status == 0 else b""
        rep = shim.build("RR", "-", f"{ila:x}", f"{tla:x}", f"{tid:x}", f"{status:x}",
                         ral, int(inc), hx(rdata))
        if status == 0:
            shim.parse(rep)
        else:
            # Deviation 1: gen740's 7 leading fields (ILA .. TID), completed
            # to the format of 5.4.2.2a with no data: reserved byte, Data
            # Length 0, Header CRC, Data CRC of no data (gen740's CRC).
            hdr = rep[:7] + bytes(4)
            rep = hdr + bytes([shim.crc(hdr), shim.crc(b"")])
            case["assembled"] = True
        case["reply"] = (rpath + rep).hex()
    return case


def target_cases(shim: Shim, rng: random.Random) -> list[dict]:
    """gen740 initiator -> this target."""
    cases = []
    kinds = ["read_inc", "read_single", "write"]
    for n in range(N_TARGET):
        kind = kinds[n % 3]
        code = random_code(rng, kind)
        length = rng.choice(LENGTHS)
        if code & VERIFY and rng.random() < 0.8:
            length = rng.choice([0, 1, 2, 3, 4, 5, 7, 8])
        if n in (40, 41):
            length = 4096
        cases.append(target_case(shim, rng, f"t{n} {kind}", code, length))
    # Directed: a length above 16 bits, and the carry across 0x00_FFFF_FFFF.
    cases.append(target_case(shim, rng, "t-big write", WRITE | REPLY | INC, BIG, 0x12_0000_0000))
    cases.append(target_case(shim, rng, "t-carry write", WRITE | REPLY | INC, 40, 0x00_FFFF_FFF0))
    cases.append(target_case(shim, rng, "t-carry read", READ_INC, 40, 0x00_FFFF_FFF0))
    assert len(cases) == TARGET_CASES
    return cases


def initiator_case(shim: Shim, rng: random.Random, n: int, kind: str, code: int,
                   length: int, cases: list[dict]) -> dict:
    inc = bool(code & INC)
    path = bytes(rng.randrange(1, 0x20) for _ in range(rng.choice([0, 0, 1, 2, 4, 8])))
    tla, ila = logical_address(rng), logical_address(rng)
    key, ext = rng.randrange(256), rng.randrange(256)
    tid = (n * 0x0101 + 0x1234) & 0xFFFF       # distinct per command
    addr = rng.randrange(1 << 32)
    ra = reply_address(rng)
    data = bytes(rng.randrange(256) for _ in range(length))
    if code & WRITE:
        pkt = shim.build("W", hx(path), f"{tla:x}", hx(ra), f"{ila:x}", f"{tid:x}",
                         f"{key:x}", f"{ext:x}", f"{addr:x}", int(inc),
                         int(bool(code & REPLY)), int(bool(code & VERIFY)), hx(data))
    else:
        pkt = shim.build("R", hx(path), f"{tla:x}", hx(ra), f"{ila:x}", f"{tid:x}",
                         f"{key:x}", f"{ext:x}", f"{addr:x}", f"{length:x}", int(inc))
    shim.parse(pkt)
    ral = pkt[len(path) + 2] & 3
    case = {"name": f"i{n} {kind} code={code:04b} len={length}",
            "params": {"code": code, "path": path.hex(), "tla": tla, "key": key,
                       "reply_addr": ra.hex(), "ila": ila, "tid": tid, "ext": ext,
                       "addr": addr, "length": length, "data": data.hex()},
            "command": pkt.hex(), "reply": None, "response": None}
    if code & WRITE and not code & REPLY:
        case["response"] = {"status": 0, "err": 0, "data": ""}
    elif code & WRITE:
        done = sum(1 for x in cases if x["params"]["code"] & WRITE and x["reply"])
        status = WRITE_STATUSES[done % len(WRITE_STATUSES)]
        rep = shim.build("WR", "-", f"{ila:x}", f"{tla:x}", f"{tid:x}", f"{status:x}", ral,
                         int(inc), int(bool(code & VERIFY)))
        shim.parse(rep)
        case["reply"] = rep.hex()
        case["response"] = {"status": status, "err": 0, "data": ""}
    elif length != BIG and rng.random() < 0.1:
        # Deviation 1: gen740's 8-byte error read reply is an incomplete
        # header to this initiator, which discards it and times out.
        status = rng.choice([1, 3, 10, 12])
        rep = shim.build("RR", "-", f"{ila:x}", f"{tla:x}", f"{tid:x}", f"{status:x}", ral,
                         int(inc), "-")
        case["name"] += " gen740-error-read-reply"
        case["reply"] = rep.hex()
        case["response"] = {"status": 0, "err": 1, "data": "", "discard_cause": 2}
    else:
        # Mostly the requested length; sometimes less (5.4.2.10b, 5.4.2.12b).
        got = length if length == BIG or rng.random() >= 0.15 else rng.randrange(length + 1)
        rdata = bytes(rng.randrange(256) for _ in range(got))
        if got != length:
            case["name"] += f" short-reply={got}"
        rep = shim.build("RR", "-", f"{ila:x}", f"{tla:x}", f"{tid:x}", "0", ral, int(inc),
                         hx(rdata))
        shim.parse(rep)
        case["reply"] = rep.hex()
        case["response"] = {"status": 0, "err": 0, "data": rdata.hex()}
    return case


def initiator_cases(shim: Shim, rng: random.Random) -> list[dict]:
    """This initiator -> gen740 target."""
    cases = []
    kinds = ["read_inc", "read_single", "write"]
    for n in range(N_INITIATOR):
        kind = kinds[n % 3]
        code = random_code(rng, kind)
        length = 4096 if n == 30 else rng.choice(LENGTHS)
        cases.append(initiator_case(shim, rng, n, kind, code, length, cases))
    cases.append(initiator_case(shim, rng, N_INITIATOR, "read_inc", READ_INC, BIG, cases))
    assert len(cases) == INITIATOR_CASES
    return cases


def main() -> None:
    commit = gen740_commit()
    shim = Shim(build_shim())
    try:
        corpus = {
            "about": "Generated by tests/interop/gen_corpus.py with gen740/spw_rmap "
                     "(https://github.com/gen740/spw_rmap, MIT); do not edit.",
            "gen740_commit": commit,
            "inputs_sha256": inputs_digest(commit),
            "config": {"tla": TLA, "key": KEY, "verify_bytes": VERIFY_BYTES,
                       "addr_width": ADDR_WIDTH},
            "target": target_cases(shim, random.Random(52)),
            "initiator": initiator_cases(shim, random.Random(51)),
        }
    finally:
        shim.close()
    CORPUS.write_bytes((json.dumps(corpus, indent=1) + "\n").encode())
    print(f"wrote {CORPUS.relative_to(ROOT).as_posix()}: {len(corpus['target'])} target, "
          f"{len(corpus['initiator'])} initiator cases", flush=True)


if __name__ == "__main__":
    sys.exit(main())
