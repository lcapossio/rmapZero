# ECSS-E-ST-50-52C compliance matrix

Author: Leonardo Capossio - bard0 design, 2026

This is a **self-assessment, not a certification**. It checks the RTL in `rtl/` (core version 1.2.0, which adds the DMA node and changes nothing in the protocol) and the C driver in `sw/` against every lettered requirement of clause 5 of ECSS-E-ST-50-52C, *SpaceWire - Remote memory access protocol* (5 February 2010). The core works at packet level only: SpaceWire links (ECSS-E-ST-50-12C) belong to the attached codec, and clause 5 of ECSS-E-ST-50-51C (protocol identification), which the Write, Read and Read-modify-write subsets also require, is assessed in its own section.

## Contents

- [Method](#method)
- [Summary](#summary)
- [Conformance statements (5.8)](#conformance-statements-58)
- [Findings](#findings)
- [Inconsistencies in the standard](#inconsistencies-in-the-standard)
- [Product characteristics (5.8.2.3b, 5.8.2.4b, 5.8.2.5b)](#product-characteristics-5823b-5824b-5825b)
- [Behaviour no test checks](#behaviour-no-test-checks)
- [Interoperability](#interoperability)
- [Protocol identification (ECSS-E-ST-50-51C)](#protocol-identification-ecss-e-st-50-51c)
- [Matrix](#matrix)

## Method

The 360 lettered items of clause 5 (5.1 to 5.8) were taken from the standard's text. Each was classified in two independent review passes, both working from the standard's text, the RTL, the specification and the tests. The 92 items where the two passes disagreed were settled by re-reading the RTL. Two findings (F4, F5) came only from the second pass. The six findings of the first assessment (core 1.0.0) are fixed in 1.1.0; each fix has a test, and the affected rows were re-classified.

The regression shows that the RTL and the Python model agree with each other. Both were written from the same reading of the standard, so passing it is not proof of conformance; each item is checked against the standard's text. The packet formats and behaviour are also checked against two independent implementations (see [Interoperability](#interoperability)).

| Status | Meaning |
|---|---|
| MET | The core does what the item requires. The evidence column names the RTL and the test case that would fail without it, where there is one (T = `cocotb_rmap_target`, I = `cocotb_rmap_initiator`, N = `cocotb_rmap_node_axil`, D = `cocotb_rmap_driver`, M = `test_model.py`, X = `cocotb_rmap_crc8`). |
| CHOICE | The standard leaves the behaviour to the implementation; the core's choice is documented. |
| INTEGRATOR | The requirement falls on the user application or the system, not the core. |
| INFO | Definitions and statements with nothing further to implement. |
| GAP | The core does not meet the item. See [Findings](#findings). |
| (S) | "should": a recommendation, not a requirement. |

## Summary

| Clause | MET | MET (S) | CHOICE | INTEGRATOR | INFO | GAP | GAP (S) | Items |
|---|---|---|---|---|---|---|---|---|
| 5.1 Packet fields | 28 | 0 | 2 | 4 | 3 | 0 | 0 | 37 |
| 5.2 CRC | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 7 |
| 5.3 Write command | 57 | 22 | 3 | 2 | 15 | 0 | 0 | 99 |
| 5.4 Read command | 51 | 14 | 4 | 2 | 16 | 0 | 0 | 87 |
| 5.5 Read-modify-write | 64 | 21 | 3 | 3 | 16 | 0 | 0 | 107 |
| 5.6 Error and status codes | 3 | 0 | 2 | 0 | 0 | 0 | 0 | 5 |
| 5.7 Node types | 6 | 2 | 1 | 1 | 0 | 0 | 0 | 10 |
| 5.8 Conformance | 4 | 1 | 0 | 0 | 3 | 0 | 0 | 8 |
| **Total** | 220 | 60 | 15 | 12 | 53 | 0 | 0 | 360 |

No item is open. The 11 GAPs and 12 "should" GAPs of core 1.0.0 (findings F1-F6) are closed in 1.1.0. Two of the closures depend on how the core is used: the reply-data discard (F2) is done by the C drivers on the PIO path and in the DMA node, and an integrator who takes reply data from the raw `m_rd` stream must discard it on `rsp_err[3:1]` (5.4.3.12a, 5.5.3.13a).

## Conformance statements (5.8)

5.8.2 defines a conformance statement for each subset. 5.8.1 also lists "Initiator and Target" but gives no statement for it.

| Subset | Requirements | Can be claimed today? | Blocked by |
|---|---|---|---|
| Target only (5.8.2.1) | 5.7.1.3 | Yes, for `rmap_target` (5.7.1.3a, b met; c is a "should") | - |
| Initiator only (5.8.2.2) | 5.7.1.2 | Yes, for `rmap_initiator`, and for `rmap_node` / `rmap_node_axil` with the target disabled | - |
| Write (5.8.2.3) | Table 5-5: 5.3, 5.6, ECSS-E-ST-50-51 clause 5 | Yes | - |
| Read (5.8.2.4) | Table 5-7: 5.4 (the table says 5.5), 5.6, ECSS-E-ST-50-51 clause 5 | Yes, with the C driver, or with an integrator that discards `m_rd` data on `rsp_err[3:1]` (5.4.3.12a) | - |
| Read-modify-write (5.8.2.5) | Table 5-9: 5.5 (the table says 5.4), 5.6, ECSS-E-ST-50-51 clause 5 | Yes, under the same condition as Read (5.5.3.13a) | - |

For a node, the Write, Read and Read-modify-write statements also rest on the application discarding the non-RMAP packets it does not support on `m_oth` (ECSS-E-ST-50-51C 5.2.3b, 5.2.3d, 5.2.4a; see [Protocol identification](#protocol-identification-ecss-e-st-50-51c)). Like the rest of this document, these statements are self-assessed.

The Target-only and Initiator-only statements rest on 5.7.1 alone, which says little about command handling; the Write, Read and Read-modify-write statements are the ones that carry weight. The characteristics tables these subsets require are in [Product characteristics](#product-characteristics-5823b-5824b-5825b).

## Findings

Found in core 1.0.0, all fixed in 1.1.0. Severity: **major** means a conforming peer could misbehave or memory could be corrupted; **minor** means reporting, statistics or documentation.

**F1 - Reserved packet type checked after the TLA (minor).** Items 5.3.3.4.6a, 5.4.3.4.6a, 5.5.3.4.6a. A command with packet type 0b10 or 0b11, a good header CRC, the reply bit set and a wrong TLA gets a reply with status 12. The standard allows only discarding it or replying with status 2 (5.x.3.4.6c). With the right TLA the core replies status 2 as allowed. Fix: in `rmap_target` `hdr_status`, test the packet type before the TLA. **Fixed in 1.1.0:** the instruction is checked first; T protocol_errors 'reserved packet type 10, bad TLA', 'reserved packet type 11, bad TLA, no reply', 'invalid code 0110, bad TLA'.

**F2 - Read and RMW reply data passed on before it is checked (major, depending on integration).** Items 5.4.3.12a, 5.5.3.13a. The initiator streams reply data to `m_rd` as it arrives. A data CRC error, a missing EOP or a short reply is only known at the end, and is then reported on `rsp_err[1..3]`, while the "receiving node shall discard" the data. The C driver returns the error, but the bytes are already in the caller's buffer. Fix: either the C driver zeroes or withholds the buffer on these errors (the node then discards the data before any application sees it), or the core buffers the reply, or this is declared a deviation. **Fixed in 1.1.0** in the C driver: on `rsp_err[3:1]` it zeroes the bytes already stored and reports a read count of 0 (D driver_discards_bad_read_data: data CRC, truncated, EEP in data, too long, RMW). The core still streams the data; the specification states that a receiver of the raw `m_rd` stream must discard it on these errors.

**F3 - Error information without a cause (minor).** Items 5.4.3.4.5b (a conditional "shall"), the matching "should" items 5.3.3.4.2b/3b/5b, 5.4.3.4.2b/3b, 5.5.3.4.2b/3b/5b, and 5.7.1.2c, 5.7.1.3c. Packets discarded without a reply (header CRC error, truncated header, EEP right after the header, non-RMAP or reply packets at the target) are only counted, in `stat_drop` and TGT_DROP_COUNT; commands at an initiator are counted with every other unexpected packet. Errors that produce a status code are recorded with that code (`stat_status`, TGT_LAST_STATUS). Fix: a drop-reason code next to the counters (TGT_LAST_DROP, INI_LAST_DROP). **Fixed in 1.1.0:** `stat_drop_cause` (target) and `stat_unexpected_cause` (initiator) give the cause of every packet discarded without a reply (at the initiator, every packet but the awaited reply, whose errors are reported in `rsp_err`), and register DROP_CAUSE (0x5C) holds the last one of each, also read by the C driver's counters (T protocol_errors checks the cause of every drop; I reply_matching_and_errors; N target_control_and_auth; D driver_discards_bad_read_data).

**F4 - Reserved reply header byte not checked (minor).** Items 5.4.3.11a/b, 5.5.3.12a/b. Byte 7 of a read or RMW reply header is reserved and zero; the initiator ignores it. The reply `22 01 0C 00 FE 12 34 01 00 00 04 9E A1 B2 C3 D4 D6` (reserved byte 0x01, header CRC recomputed) is accepted as a valid read reply. A conforming target never sends it, hence minor; the standard asks for "other error in the header" to be discarded. Fix: in `rmap_initiator` `R_HDR`, discard and count a read/RMW reply whose byte 7 is not zero; add the case to the model and the tests. **Fixed in 1.1.0:** the reply above is discarded as invalid (cause 5) and the command times out; also for RMW replies (I reply_matching_and_errors).

**F5 - Authorisation hook without ILA and TID (minor).** Items 5.3.3.4.8a, 5.4.3.4.9a, 5.5.3.4.15a. The target shall pass TLA, instruction, key, ILA, TID, extended address, address and length to the target user application. The core checks TLA and key itself (`cfg_tla`, `cfg_key`) and presents instruction, extended address, address and length on `auth_*`, but not ILA or TID, so an application cannot authorise by initiator. Fix: add `auth_ila`, `auth_tid` (and `auth_tla`, `auth_key` for completeness). **Fixed in 1.1.0:** `auth_tla`, `auth_key`, `auth_ila` and `auth_tid` added, on `rmap_target`, `rmap_node` and `rmap_node_axil` (T authorisation_hook 'hook fields', N target_control_and_auth).

**F6 - A node with its target disabled is not an initiator-only node (documentation).** Item 5.7.1.2b. `rmap_node_axil` with TGT_ENABLE clear answers commands with status 10 (when a reply is requested) instead of discarding them. That is allowed for a target (5.7.2c) but not for an initiator-only node. `rmap_initiator` alone discards commands. Fix: say so in the specification, or let a disabled target discard commands. **Fixed in 1.1.0:** with the target disabled, the demultiplexer sends commands to the initiator, which discards them (cause 4); no reply is sent, so a remote initiator times out instead of getting status 10 (N target_control_and_auth).

## Inconsistencies in the standard

The core follows the reading given here; each is also in the specification's interpretation notes.

1. **Table 5-4, status 7** lists "EEP immediately after the header CRC" among the early-EEP cases, but 5.3.3.4.3a, 5.4.3.4.3a and 5.5.3.4.3a say such a packet is discarded with no reply. The core discards it.
2. **5.3.3.12a, 5.4.3.13a, 5.5.3.14a** tell the initiator to discard a reply "with the command/reply bit clear (0)", but every reply has that bit clear (packet type 0b00). Read as the reserved bit or a non-reply packet type: the core takes only packet type 0b00 with the reserved bit clear as a reply.
3. **Table 5-7** (read subset) cites clause 5.5 and **Table 5-9** (RMW subset) cites clause 5.4; the read command is 5.4 and RMW is 5.5.
4. **5.5.2.10b** makes the Data Length of an RMW reply the length of the data returned, but the note to **5.5.3.11c** says that after a memory error it holds the amount requested. The core follows 5.5.2.10b, a requirement, over the note, which is informative: its RMW memory-error reply has Data Length 0 and no data. OpenRMAP follows the note (see [Interoperability](#openrmap)).

## Product characteristics (5.8.2.3b, 5.8.2.4b, 5.8.2.5b)

In the format of the standard's Tables 5-6, 5-8 and 5-10. Data byte *i* of a command or reply goes to or comes from byte address *address + i*; the AXI4-Lite bus is 32 bits wide with byte strobes.

### Write command

| Write command | Supported | Maximum data length (bytes) | Non-aligned access accepted |
|---|---|---|---|
| 8-bit write | Yes | 16 777 215 | Yes |
| 16-bit write | Yes | 16 777 215 | Yes |
| 32-bit write | Yes | 16 777 215 | Yes |
| 64-bit write | Yes | 16 777 215 | Yes |
| Verified write | Yes | VERIFY_BYTES (default 8, 8 to 64) | Yes |

| Item | Value |
|---|---|
| Word or byte address | Byte address, any alignment |
| Endian order | Little endian: the first data byte goes to the lowest byte address, the least significant byte lane of the 32-bit word |
| Accepted logical addresses | One: `cfg_tla` (in `rmap_node_axil` the TGT_CFG register, reset `0xFE`) |
| Target logical address in reply | The command's TLA |
| Accepted keys | One: `cfg_key` (in `rmap_node_axil` the TGT_CFG register, reset `0x00`) |
| Accepted address ranges | `0x00_0000_0000` to 2^ADDR_WIDTH - 1 (ADDR_WIDTH default 32, up to 40); further limited by the authorisation hook |
| Address incrementation | Incrementing and non-incrementing (a non-incrementing access stays on one 32-bit word and walks its byte lanes) |
| Status codes returned | 0 to 7, 9, 10, 12 |

### Read command

| Read command | Supported | Maximum data length (bytes) | Non-aligned access accepted |
|---|---|---|---|
| 8-bit read | Yes | 16 777 215 | Yes |
| 16-bit read | Yes | 16 777 215 | Yes |
| 32-bit read | Yes | 16 777 215 | Yes |
| 64-bit read | Yes | 16 777 215 | Yes |

| Item | Value |
|---|---|
| Word or byte address | Byte address, any alignment |
| Endian order | Little endian: the first data byte comes from the lowest byte address |
| Accepted logical addresses | One: `cfg_tla` (in `rmap_node_axil` the TGT_CFG register, reset `0xFE`) |
| Target logical address in reply | The command's TLA |
| Accepted keys | One: `cfg_key` (in `rmap_node_axil` the TGT_CFG register, reset `0x00`) |
| Accepted address ranges | `0x00_0000_0000` to 2^ADDR_WIDTH - 1; further limited by the authorisation hook |
| Address incrementation | Incrementing and non-incrementing |
| Status codes returned | 0, 1, 2, 3, 6, 10, 12 |

A memory error after the reply header has gone ends the reply with EEP (5.4.2.12b); an error found before it gives a status reply with no data.

### Read-modify-write command

| Read-modify-write command | Supported | Data length (bytes) | Non-aligned access accepted |
|---|---|---|---|
| 8-bit RMW | Yes | 2 (1 data + 1 mask) | Yes |
| 16-bit RMW | Yes | 4 | Yes |
| 24-bit RMW | Yes | 6 | Yes |
| 32-bit RMW | Yes | 8 | Yes |
| Zero-length RMW | Yes | 0 | - |

| Item | Value |
|---|---|
| Word or byte address | Byte address, any alignment; bytes on either side of a word boundary are handled |
| Endian order | Little endian, as for write and read |
| Mask | New value = (data AND mask) OR (old AND NOT mask), per byte |
| Accepted logical addresses | One: `cfg_tla` (in `rmap_node_axil` the TGT_CFG register, reset `0xFE`) |
| Target logical address in reply | The command's TLA |
| Accepted keys | One: `cfg_key` (in `rmap_node_axil` the TGT_CFG register, reset `0x00`) |
| Accepted address ranges | `0x00_0000_0000` to 2^ADDR_WIDTH - 1; further limited by the authorisation hook |
| Address incrementation | Incrementing |
| Status codes returned | 0 to 7, 10, 11, 12 |

Memory is written only after the data, mask, data CRC and EOP have been checked and the command authorised. A memory error part way through is reported with status 1; bytes already modified are not restored.

## Behaviour no test checks

The seven untested behaviours listed in the first assessment now have tests: `auth_req` timing and truncated or corrupt RMW packets (T rmw_checks_before_authorisation), RMW write errors after a good read (T rmw_write_error_after_read), the extended address and the carry across `0x00_FFFF_FFFF` (T extended_address_40bit, run with ADDR_WIDTH = 40), data lengths above 16 bits (T large_data_length, 65 541 bytes), RMW reply errors (I reply_matching_and_errors) and the verified-write body errors (T protocol_errors). Rows whose evidence names only RTL signals or states, with no test case, rest on reading the RTL. Verilator code coverage (`python build.py coverage`, all benches but `board`) reaches, on the tested parameter sets, every line, branch and expression term of `rtl/` that the RTL can reach, except one expression term that Verilator does not count although the tests exercise it; the README (Verification) lists the points missed and why. It led to tests for DECERR responses (T memory_error_variants), a streamed-write memory error together with a packet error (T memory_error_variants), the target's EEP held by a stalled output (T memory_error_variants), an aborted response held until its EEP is taken and ABORT in the cycle a reply ends (I abort_response_waits_for_eep, abort_with_final_reply_character), empty packets at the initiator (I empty_packets_counted), and the target event interrupts and STATS_CLEAR against target events (N target_events_irq_and_clears).

## Interoperability

The regression's model and the RTL come from one reading of the standard. Two benches test that reading against other people's: `interop` against packets built by a software library, and `openrmap` against an RMAP target and initiator in VHDL.

### gen740/spw_rmap

The `interop` bench (`tests/cocotb_rmap_interop.py`) checks `rmap_node` against packets built by [gen740/spw_rmap](https://github.com/gen740/spw_rmap) v1.0.0 (MIT), an open-source C++ RMAP library written independently of this core. `tests/interop/gen_corpus.py` drives gen740's packet builders and parser to produce a fixed corpus; the simulation replays it. This bench and `openrmap` below both run with the target's memory bursts off (AXI4-Lite) and on (`MEM_BURST` 16).

- **Target:** 163 read (incrementing and single-address) and write commands (every combination of verify, reply and increment) built by gen740 go to the target: 160 random, plus a 65,541-byte write (a Data Length above 16 bits) and a write and a read that carry across address 0x00_FFFF_FFFF. The corpus covers reply addresses of 0 to 12 bytes (leading zeros, all-zero fields, logical-address bytes), 40-bit addresses, TIDs 0x0000 and 0xFFFF, and status 3 (invalid key), 9 (verify buffer overrun) and 12 (invalid target logical address). 122 replies must equal the reply gen740 builds, byte for byte; 20 error read replies, which gen740 builds in a non-standard form, are compared byte for byte with gen740's leading fields completed to the standard format (see below); 21 commands ask for no reply, and none must be sent. For every command the target must report the expected status once (`tgt_stat_done`), route nothing to `m_oth`, leave memory holding exactly the written data, and put the bytes of a single-address write on the bus one at a time, in order.
- **Initiator:** given the parameters of 121 commands (target paths of up to 8 bytes, reply addresses, every write flag, lengths 0 to 4096 and one read of 65,541 bytes), the initiator must send exactly the bytes gen740 builds. gen740's replies are fed back: write replies with every status code, read replies with data, 11 of them shorter than requested (5.4.2.10b), and 5 of gen740's non-standard error read replies, which the initiator must discard. The response status, errors, TID, `rsp_len` and read data must match, and each discard must be the expected one.

**Result:** every command and reply in the corpus is handled as expected. Before use, gen740 was checked against the four Annex A.4 command/reply pairs: it reproduces and parses all eight packets byte for byte, once the SpaceWire address prefixes are added outside it (see below).

gen740 deviates from ECSS-E-ST-50-52C in two ways that the corpus works around:

| gen740 behaviour | Standard | Corpus |
|---|---|---|
| A read reply with a non-zero status is built, and expected by its parser, as 8 bytes: no reserved byte, Data Length, data or Data CRC. | 5.4.2.2a gives a single read reply format (Figure 5-9), which this core uses for every status. | The expected target error read reply is gen740's first 7 bytes (ILA, protocol identifier, instruction, status, TLA, TID), followed by the reserved byte, Data Length 0, and the header and data CRCs computed with gen740's CRC routine; the target's reply must equal it byte for byte. Five 8-byte error replies from gen740 are fed to the initiator, which must discard them as an incomplete header (initiator drop cause 2) and time out. |
| Its packet builders refuse SpaceWire address bytes of 0x20 and above in the target and reply SpaceWire addresses. | 5.1.1b and 5.1.6f provide for path and regional addressing in these fields, and the note to ECSS-E-ST-50-51C 5.2.1a allows logical and regional addresses; the Annex A.4 examples use logical-address bytes (0x99, 0xAA, ...) there. | Reply SpaceWire addresses are added outside gen740; target paths use path bytes 0x01 to 0x1F. ILAs and TLAs are kept from 32 to 254, the logical-address range of ECSS-E-ST-50-12C (255 is reserved). |

Limits: gen740 does not implement read-modify-write (the `openrmap` bench covers it), and it builds and parses packets only; it has no target or initiator behaviour. Its author has not been told about the deviations above.

### OpenRMAP

The `openrmap` bench (`tests/cocotb_rmap_openrmap.py`, `tb/rmap_openrmap_tb.v`) runs `rmap_node` together with `omap_core` of [OpenRMAP](https://github.com/open-space-hdl/openrmap) v1.0.0, an RMAP target and initiator in VHDL-2008 written independently of this core, with its own ECSS-E-ST-50-52C compliance matrix. Icarus Verilog does not simulate VHDL, so GHDL synthesises `omap_core` (with its Open Logic ft dependency, pinned to the commit OpenRMAP pins) into a Verilog netlist (`tests/interop/openrmap_netlist.py`). The netlist is built into `sim_build/` and never committed. The bench passes with the netlists of GHDL 4.1 (the CI package) and 6.0. The cores are not wired to each other: the bench carries packets between them as a SpaceWire network would, removing the leading path address bytes, with random back-pressure on every stream, and records every packet.

- **Annex A.4:** each core sends the four Annex A.4 commands to the other. All 16 packets on the wire must equal the standard's bytes, and the responses and memory must follow.
- **Random traffic:** 200 commands in each direction: incrementing and single-address reads, every write form, and read-modify-write, with lengths up to 1024, target paths of up to 8 bytes, reply addresses of 0 to 12 bytes, and invalid keys and logical addresses. Every packet on the wire, each initiator's response (status, TID, data, `rsp_len` or the confirmed Data Length), each target's indication (`tgt_stat_done`, OpenRMAP's `Ind_*`) and both memories must match `rmap_model`. OpenRMAP's packet builders and target are therefore also a cross-check of the reference model.
- **Concurrent:** both directions at once under heavier back-pressure, with OpenRMAP's initiator up to four commands ahead.
- **Documented differences:** directed commands where the two cores' documented choices differ. Each target must behave as its own documentation says, and each initiator must handle the other's reply.
- **Faults:** the bench alters packets on their way. Commands get a header or data CRC error, a header cut short by EOP or EEP, an EEP straight after the header, data ended early by EOP or EEP, a byte too many, or data after a read command. Replies get a header or data CRC error, data cut short by EOP or EEP, a missing data CRC, a byte after the data CRC, or an EEP in place of the EOP. Memory errors (AXI SLVERR) hit writes, verified writes, reads at the first or a later word, single-address reads, and the read or the write of an RMW. Every case runs in both directions; the target's reply and indication, the initiator's response and both memories are checked.

**Result:** both cores agree on every packet of the Annex A.4 pairs and of the random and concurrent traffic. The differences found are documented choices of one core or the other; none breaks a requirement of the standard:

| Case | rmap_node | OpenRMAP | Basis |
|---|---|---|---|
| Verified write of 9 to 256 bytes | Status 9 (verify buffer `VERIFY_BYTES`, 8 in the bench) | Executed (256-byte buffer, `BufferBytes_g`) | 5.3.3.6.2 note: the buffer size is implementation dependent. Both give status 9 above their buffer. |
| Single-address access not word-aligned, or not whole words | Executed: the byte lanes of the word in turn ([spec, Memory mapping](rmap_spec.md#memory-mapping)) | Status 10 (its documented restriction) | 5.3.3.5.4 note 1 allows a target to reject a command for such reasons. |
| Invalid command code with the reply bit set and the write bit clear (0b0110) | Status 2 in the read reply format (the format follows the write bit) | Status 2 in the write reply format | 5.x.3.4.7 and 5.6 do not give the format. Each initiator expects the format of the instruction's write bit, so each discards the other core's reply and times out: rmap_node as an incomplete header (initiator drop cause 2), OpenRMAP with timeout confirmation 2. |

Both cores agree on the rest of the directed cases: status 10 for a non-zero extended address with a 32-bit memory address, status 11 for RMW lengths 3 and 10, and status 12 for a command with both a wrong key and a wrong logical address (the logical address is checked first). OpenRMAP's error read replies use the full format of 5.4.2.2a.

**Faults:** both targets answer every command fault as `rmap_model` says. A header CRC error, a cut header or an EEP straight after the header discards the command without a reply (OpenRMAP indicates an EEP straight after the header with status 7); the data faults give status 4, 5, 6 or 7. Both initiators reject every corrupted reply. rmap_node discards one with a header CRC error (initiator drop cause 1) and times out, and flags the others in `rsp_err`: 2 for a data CRC error, 4 for a reply cut short or ended by EEP, 8 for extra characters. OpenRMAP confirms them with a data error (1), or a timeout (2) after a header CRC error. A write memory error gives status 1 from both. The replies to read and RMW memory errors differ, within the options of the standard:

| Case | rmap_node | OpenRMAP | Basis |
|---|---|---|---|
| Read memory error | Reading stops at the error. On the first word: a status-1 reply with no data. Later: the header (status 0, full Data Length), the data read before the error, then EEP | The header (status 0, full Data Length), then every requested byte, those of failed words as 0x00, then EEP; the indication has status 1 | 5.4.3.10c option 1 for both. Stopping at the error (5.4.3.10a) is a "should". |
| RMW memory error | Status 1, Data Length 0, no data, Data CRC 0x00, EOP | Status 1 and the requested Data Length; after a read error no data and a Data CRC of 0x00, after a write error the data read and its Data CRC; EOP | 5.5.3.11c option 2 for both. 5.5.2.10b makes the Data Length the length of the data returned; the note to 5.5.3.11c says it is the amount requested ([inconsistency 4](#inconsistencies-in-the-standard)). |

Each initiator handles the other's memory-error replies. rmap_node flags OpenRMAP's read-error replies (EEP) as truncated (`rsp_err` 4), reports its RMW read-error reply (no data for a non-zero Data Length) as status 1 with `rsp_err` 4, and reports its RMW write-error reply as status 1 with the data. OpenRMAP confirms rmap_node's replies with status 1, or with a data error when the reply ends with EEP.

Setup notes: OpenRMAP is built with a 32-bit AXI address (it rejects address bits above `AxiAddrWidth_g` with status 10, and the Annex A.4 examples use 0xA0000000); the bench memory decodes the low 16 bits. Its reset configuration is used: logical address 0xFE, key 0x00, every window open. Limits: OpenRMAP is a second hardware implementation, but both run in one simulator here, OpenRMAP as a synthesised netlist rather than its VHDL.

## Protocol identification (ECSS-E-ST-50-51C)

The Write, Read and Read-modify-write subsets also require clause 5 of ECSS-E-ST-50-51C, *SpaceWire - Protocol identification* (5 February 2010). Its 14 lettered items are assessed here in the same way; as above, the standard's text is not reproduced. "node bench" is `cocotb_rmap_node`.

| Item | Clause | Status | Evidence |
|---|---|---|---|
| 5.2.1a | 5.2.1 Addressing | MET | the target and the demultiplexer take the first byte of a packet as its logical address; the initiator sends the target SpaceWire address, then the TLA (`cmd_path`, `cmd_tla`), and routers strip the address; T, I ecss_annex_a4_vectors, I command_encoding |
| 5.2.1b | 5.2.1 Addressing | MET | TGT_CFG resets to logical address 0xFE (`rmap_node_axil`); N registers_reset_and_map. On the bare cores `cfg_tla` is a port the integrator ties (README example: 0xFE) |
| 5.2.1c | 5.2.1 Addressing | CHOICE | 0xFE is not ignored: it is handled like any other logical address (accepted when it equals `cfg_tla`) |
| 5.2.1d | 5.2.1 Addressing | CHOICE | one logical address is accepted, `cfg_tla` |
| 5.2.2a | 5.2.2 Protocol Identifier | MET | the identifier is the second byte: target (`hidx` 1), initiator (`ridx` 1), demultiplexer (second character); both cores send 0x01 there; T, I ecss_annex_a4_vectors |
| 5.2.2b | 5.2.2 Protocol Identifier | MET | 0x00 is never taken as RMAP: the target and initiator discard it, the demultiplexer passes it to `m_oth`; T protocol_errors 'extended protocol id', I reply_matching_and_errors, node bench mixed_traffic |
| 5.2.2c | 5.2.2 Protocol Identifier | MET | the cores send only 0x01 (`PROTOCOL_ID`); what the application sends on `s_oth` is its own; T protocol_errors 'protocol id 0xFF' (discarded on receipt) |
| 5.2.3a | 5.2.3 Extended Protocol Identifier | INFO | extended identifiers are not supported (optional, note 2 of 5.2.3a) |
| 5.2.3b | 5.2.3 Extended Protocol Identifier | INTEGRATOR | `rmap_target` and `rmap_initiator` discard a packet with identifier 0x00 (causes 6 and 7); `rmap_node` passes it to `m_oth`, where the application discards it unless it supports extended identifiers (tie `m_oth_tready` = 1 to drop every non-RMAP packet, spec Node); T protocol_errors 'extended protocol id', I reply_matching_and_errors, node bench mixed_traffic |
| 5.2.3c | 5.2.3 Extended Protocol Identifier | MET | the cores never send an extended identifier |
| 5.2.3d | 5.2.3 Extended Protocol Identifier | INTEGRATOR | as 5.2.3b: every packet with identifier 0x00 is discarded by the cores or passed to `m_oth` |
| 5.2.4a | 5.2.4 Ignoring unknown protocols | INTEGRATOR | as 5.2.3b for every identifier other than 0x01: the cores discard them, the node passes them to `m_oth` for the application's own protocols; T protocol_errors 'non-RMAP protocol', 'protocol id 0xF0', I reply_matching_and_errors, node bench mixed_traffic (0x00, 0x02, 0xEE, 0xF5, 0xFF) |
| 5.2.5a | 5.2.5 Allocation | MET | RMAP uses identifier 1 (Table 5-1) |
| 5.2.5b | 5.2.5 Allocation | INFO | the core assigns no identifier in 240 to 254; the application may use them on `m_oth` / `s_oth` |

Totals: MET 7, CHOICE 2, INTEGRATOR 3, INFO 2, no GAP. The three INTEGRATOR items are met by `rmap_target` and `rmap_initiator` on their own; in a node they fall on whatever the application connects to `m_oth`.

## Matrix

One row per lettered item, in the standard's order. The title column is the clause title; the standard's text itself is not reproduced. Evidence names RTL signals or states and test cases; "spec" means [rmap_spec.md](rmap_spec.md).

| Item | Clause | Status | Evidence |
|---|---|---|---|
| 5.1.1a | 5.1.1 Target SpaceWire Address field | MET | initiator sends cmd_path (MAX_PATH bytes); routers strip it; I command_encoding |
| 5.1.1b | 5.1.1 Target SpaceWire Address field | INFO | permission; any path bytes are sent as given |
| 5.1.1c | 5.1.1 Target SpaceWire Address field | INTEGRATOR | path length 0 when routing by logical address |
| 5.1.2a | 5.1.2 Target Logical Address field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.3a | 5.1.3 Protocol Identifier field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.3b | 5.1.3 Protocol Identifier field | MET | rmap_rx_demux routes 0x01 only; target drops other IDs; T protocol_errors 'non-RMAP protocol' |
| 5.1.4.1a | 5.1.4.1 General | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.4.2a | 5.1.4.2 Packet type field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.4.2b | 5.1.4.2 Packet type field | INFO | reserved types handled per 5.x.3.4.6 |
| 5.1.4.3a | 5.1.4.3 Command field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.4.3b | 5.1.4.3 Command field | MET | rmap_target c_valid decode (Table 5-1); T protocol_errors 'invalid code 0000/0101/0110' |
| 5.1.4.4a | 5.1.4.4 Reply Address length field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.5a | 5.1.5 Key field | MET | cfg_key compare; T protocol_errors 'bad key', 'bad key read' |
| 5.1.6a | 5.1.6 Reply Address field | MET | RA length 0/4/8/12; T command_variants |
| 5.1.6b | 5.1.6 Reply Address field | MET | ra_bytes = 4 x RA length field; T command_variants |
| 5.1.6c | 5.1.6 Reply Address field | MET | ra_first_c stripping; M test_reply_address_stripping (Table 5-3); T command_variants |
| 5.1.6d | 5.1.6 Reply Address field | MET | ra_first_c stripping; M test_reply_address_stripping (Table 5-3); T command_variants |
| 5.1.6e | 5.1.6 Reply Address field | MET | ra_first_c stripping; M test_reply_address_stripping (Table 5-3); T command_variants |
| 5.1.6f | 5.1.6 Reply Address field | INTEGRATOR | reply address bytes are sent as given; the system chooses them |
| 5.1.6g | 5.1.6 Reply Address field | INFO | examples; all Table 5-3 rows are unit tests (M test_reply_address_stripping) |
| 5.1.6h | 5.1.6 Reply Address field | INTEGRATOR | initiator user uses RA length 0 for logical-address replies |
| 5.1.6i | 5.1.6 Reply Address field | CHOICE | no implicit return address: the reply goes only where the Reply Address says |
| 5.1.7a | 5.1.7 Initiator Logical Address field | INTEGRATOR | cmd_ila set by the user (0xFE without a logical address) |
| 5.1.8a | 5.1.8 Transaction Identifier field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.8b | 5.1.8 Transaction Identifier field | MET | target copies TID; initiator matches TID; I reply_matching_and_errors |
| 5.1.8c | 5.1.8 Transaction Identifier field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.9a | 5.1.9 Extended Address field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors; T extended_address_40bit (ADDR_WIDTH 40) |
| 5.1.10a | 5.1.10 Address field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.10b | 5.1.10 Address field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.11a | 5.1.11 Data Length field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors; T large_data_length (65 541 bytes) |
| 5.1.11b | 5.1.11 Data Length field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors; T large_data_length (65 541 bytes) |
| 5.1.12a | 5.1.12 Header CRC field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.13a | 5.1.13 Data field | CHOICE | byte order documented: data byte i -> byte address addr+i, little-endian lanes (spec Memory mapping; characteristics table) |
| 5.1.14a | 5.1.14 Mask field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.15a | 5.1.15 Data CRC field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.16a | 5.1.16 Reply SpaceWire Address field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.1.17a | 5.1.17 Status field | MET | header layout; M test_command_header_layout; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.2a | 5.2 Cyclic Redundancy Code | MET | rtl/rmap_crc8.v; X crc8_exhaustive (65,536 pairs vs model); M test_crc_matches_standard_table_head, test_crc_residue_is_zero; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.2b | 5.2 Cyclic Redundancy Code | MET | rtl/rmap_crc8.v; X crc8_exhaustive (65,536 pairs vs model); M test_crc_matches_standard_table_head, test_crc_residue_is_zero; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.2c | 5.2 Cyclic Redundancy Code | MET | rtl/rmap_crc8.v; X crc8_exhaustive (65,536 pairs vs model); M test_crc_matches_standard_table_head, test_crc_residue_is_zero; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.2d | 5.2 Cyclic Redundancy Code | MET | rtl/rmap_crc8.v; X crc8_exhaustive (65,536 pairs vs model); M test_crc_matches_standard_table_head, test_crc_residue_is_zero; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.2e | 5.2 Cyclic Redundancy Code | MET | rtl/rmap_crc8.v; X crc8_exhaustive (65,536 pairs vs model); M test_crc_matches_standard_table_head, test_crc_residue_is_zero; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.2f | 5.2 Cyclic Redundancy Code | MET | CRC of zero bytes is 0x00; T protocol_errors zero-length cases |
| 5.2g | 5.2 Cyclic Redundancy Code | MET | rtl/rmap_crc8.v; X crc8_exhaustive (65,536 pairs vs model); M test_crc_matches_standard_table_head, test_crc_residue_is_zero; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.1a | 5.3.1.1 Fields | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.2a | 5.3.1.2 Target SpaceWire Address field | INFO | as the referenced clause |
| 5.3.1.3a | 5.3.1.3 Target Logical Address field | INFO | as the referenced clause |
| 5.3.1.4a | 5.3.1.4 Protocol Identifier field | INFO | as the referenced clause |
| 5.3.1.5.1a | 5.3.1.5.1 Instruction field format | INFO | as the referenced clause |
| 5.3.1.5.2a | 5.3.1.5.2 Packet type field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.5.3a | 5.3.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.5.3b | 5.3.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.5.3c | 5.3.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.5.3d | 5.3.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.5.4a | 5.3.1.5.4 Reply Address length field | INTEGRATOR | the core sends cmd_ra_words as given; the C driver pads the reply address to the fewest words (sw/rmap_node.c) |
| 5.3.1.6a | 5.3.1.6 Key field | INFO | as the referenced clause |
| 5.3.1.7a | 5.3.1.7 Reply Address field | INFO | as the referenced clause |
| 5.3.1.8a | 5.3.1.8 Initiator Logical Address field | INFO | as the referenced clause |
| 5.3.1.9a | 5.3.1.9 Transaction Identifier field | INFO | as the referenced clause |
| 5.3.1.10a | 5.3.1.10 Extended Address field | INFO | as the referenced clause |
| 5.3.1.10b | 5.3.1.10 Extended Address field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.11a | 5.3.1.11 Address field | INFO | as the referenced clause |
| 5.3.1.11b | 5.3.1.11 Address field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.12a | 5.3.1.12 Data Length field | INFO | as the referenced clause |
| 5.3.1.13a | 5.3.1.13 Header CRC field | MET | generated over the field as specified; T, I, M ecss_annex_a4_vectors (byte for byte) |
| 5.3.1.14a | 5.3.1.14 Data field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.1.15a | 5.3.1.15 Data CRC field | MET | generated over the field as specified; T, I, M ecss_annex_a4_vectors (byte for byte) |
| 5.3.1.16a | 5.3.1.16 EOP character | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.1a | 5.3.2.1 Format | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.2a | 5.3.2.2 Reply SpaceWire Address field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.2b | 5.3.2.2 Reply SpaceWire Address field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.3a | 5.3.2.3 Initiator Logical Address field | INFO | as the referenced clause |
| 5.3.2.4a | 5.3.2.4 Protocol Identifier field | INFO | as the referenced clause |
| 5.3.2.5a | 5.3.2.5 Instruction field | INFO | as the referenced clause |
| 5.3.2.5b | 5.3.2.5 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.5c | 5.3.2.5 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.5d | 5.3.2.5 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.6a | 5.3.2.6 Status field | INFO | as the referenced clause |
| 5.3.2.6b | 5.3.2.6 Status field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.7a | 5.3.2.7 Target Logical Address field | CHOICE | target returns the command's TLA; initiator accepts either (I reply_matching_and_errors, other TLA) |
| 5.3.2.8a | 5.3.2.8 Transaction Identifier field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.2.9a | 5.3.2.9 Header CRC field | MET | generated over the field as specified; T, I, M ecss_annex_a4_vectors (byte for byte) |
| 5.3.2.10a | 5.3.2.10 EOP character | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.3.2a | 5.3.3.2 Write request | MET | cmd_valid descriptor (initiator user request) |
| 5.3.3.2b | 5.3.3.2 Write request | INTEGRATOR | the command descriptor (cmd_*) and s_wr carry every listed item; the application supplies them |
| 5.3.3.3a | 5.3.3.3 Write command | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.3.3.4.1a | 5.3.3.4.1 Protocol identifier | MET | rmap_rx_demux / target protocol ID check; T protocol_errors 'non-RMAP protocol' |
| 5.3.3.4.2a | 5.3.3.4.2 Incomplete header | MET | T protocol_errors 'truncated header', 'truncated header EEP', 'empty packet', 'empty packet EEP', 'one byte' |
| 5.3.3.4.2b | 5.3.3.4.2 Incomplete header | MET (S) | recorded: stat_drop pulse with stat_drop_cause 2 (EOP; 3 for EEP), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.3.3.4.3a | 5.3.3.4.3 Error End of Packet | MET | eep_post_hdr discard; T protocol_errors 'EEP right after ... header' |
| 5.3.3.4.3b | 5.3.3.4.3 Error End of Packet | MET (S) | recorded: stat_drop pulse with stat_drop_cause 4 (EEP after the header), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.3.3.4.4a | 5.3.3.4.4 Header CRC check | MET | rx_crc check at header end |
| 5.3.3.4.5a | 5.3.3.4.5 Header CRC error | MET | T protocol_errors 'header CRC error' |
| 5.3.3.4.5b | 5.3.3.4.5 Header CRC error | MET (S) | recorded: stat_drop pulse with stat_drop_cause 1 (header CRC), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.3.3.4.6a | 5.3.3.4.6 Unused packet type | MET | the instruction is checked before the TLA (hdr_status): a reserved packet type gets a status-2 reply when the reply bit is set (6c), else it is discarded, whatever the TLA; T 'reserved packet type 10/11', 'reserved packet type 10, bad TLA', 'reserved packet type 11, bad TLA, no reply' |
| 5.3.3.4.6b | 5.3.3.4.6 Unused packet type | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.4.6c | 5.3.3.4.6 Unused packet type | CHOICE | status-2 reply sent when the reply bit is set |
| 5.3.3.4.7a | 5.3.3.4.7 Invalid command code | MET | T protocol_errors 'invalid code 0000/0101/0110 (reply bit)' |
| 5.3.3.4.7b | 5.3.3.4.7 Invalid command code | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.4.8a | 5.3.3.4.8 Write data request action | MET | auth_tla, auth_instr, auth_key, auth_ila, auth_tid, auth_ext_addr, auth_addr, auth_len, stable while auth_req is high; TLA and key are also checked in the core (cfg_tla, cfg_key); T authorisation_hook 'hook fields', N target_control_and_auth |
| 5.3.3.5.1a | 5.3.3.5.1 Write operation authorisation | MET | auth_req/auth_ack/auth_ok hook; T authorisation_hook |
| 5.3.3.5.2a | 5.3.3.5.2 Invalid key | MET | cfg_key; T 'bad key' / 'bad key read' / 'rmw bad key' |
| 5.3.3.5.2b | 5.3.3.5.2 Invalid key | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.5.3a | 5.3.3.5.3 Invalid logical address | MET | cfg_tla; T 'bad TLA' / 'rmw bad TLA' |
| 5.3.3.5.3b | 5.3.3.5.3 Invalid logical address | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.5.4a | 5.3.3.5.4 Command rejection | MET | address range and auth_ok = 0 give status 10; T authorisation_hook, 'address beyond ADDR_WIDTH' |
| 5.3.3.5.4b | 5.3.3.5.4 Command rejection | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.6.1a | 5.3.3.6.1 Write data action | MET | T write_then_read_all_alignments, random_with_backpressure |
| 5.3.3.6.2a | 5.3.3.6.2 Verify-Data-Before-Write bit set | MET | VERIFY_BYTES buffer, written after CRC + EOP; T 'verified bad CRC' |
| 5.3.3.6.3a | 5.3.3.6.3 Buffer space exceeded | MET | header check h_len > VERIFY_BYTES -> 9; T 'verify overrun' |
| 5.3.3.6.3b | 5.3.3.6.3 Buffer space exceeded | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.6.4a | 5.3.3.6.4 Verify-Data-Before-Write action | MET | S_EXEC from vbuf; T command_variants |
| 5.3.3.6.5a | 5.3.3.6.5 Data CRC error | MET | T 'verified bad CRC' |
| 5.3.3.6.5b | 5.3.3.6.5 Data CRC error | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.6.6a | 5.3.3.6.6 Unexpected EOP | MET | T 'verified early EOP' |
| 5.3.3.6.6b | 5.3.3.6.6 Unexpected EOP | MET (S) | stat_status = 5; TGT_LAST_STATUS |
| 5.3.3.6.7a | 5.3.3.6.7 More data than expected | MET | S_EOP data char -> 6, rest skipped; T 'too much data', 'verified too much data' |
| 5.3.3.6.7b | 5.3.3.6.7 More data than expected | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.6.8a | 5.3.3.6.8 Error End of Packet | MET | S_DATA/S_DCRC/S_EOP EEP -> 7, nothing written; T 'verified EEP in data' |
| 5.3.3.6.8b | 5.3.3.6.8 Error End of Packet | MET (S) | stat_status = 7 |
| 5.3.3.6.9a | 5.3.3.6.9 Verify-Data-Before-Write bit not set | MET | c_stream: data written as it arrives |
| 5.3.3.6.10a | 5.3.3.6.10 Data CRC error | MET | status 4 after streamed data; T 'bad data CRC' |
| 5.3.3.6.11a | 5.3.3.6.11 Unexpected EOP | MET | writes stop; status 5; T 'early EOP in data', 'early EOP before data CRC' (a partial word is not written) |
| 5.3.3.6.11b | 5.3.3.6.11 Unexpected EOP | MET (S) | stat_status = 5 |
| 5.3.3.6.12a | 5.3.3.6.12 More data than expected | MET | data length bytes written, status 6; T 'too much data' |
| 5.3.3.6.12b | 5.3.3.6.12 More data than expected | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.6.13a | 5.3.3.6.13 Error End of Packet | MET | writes stop; status 7; T 'EEP in data', 'EEP after data CRC' |
| 5.3.3.6.13b | 5.3.3.6.13 Error End of Packet | MET (S) | stat_status = 7 |
| 5.3.3.6.14a | 5.3.3.6.14 Increment bit | CHOICE | single-address access keeps the word address and walks byte lanes (spec Memory mapping); T write_then_read_all_alignments |
| 5.3.3.6.14b | 5.3.3.6.14 Increment bit | MET | incrementing byte addresses; T write_then_read_all_alignments |
| 5.3.3.7a | 5.3.3.7 Write data indication | MET (S) | stat_done / stat_status; TGT_DONE_COUNT |
| 5.3.3.7b | 5.3.3.7 Write data indication | MET (S) | stat_status = 1 on a memory error; TGT_ERROR_COUNT |
| 5.3.3.8a | 5.3.3.8 Write reply | MET | T command_variants, random_with_backpressure |
| 5.3.3.8b | 5.3.3.8 Write reply | MET | T 'bad TLA no reply', 'stream write no reply' |
| 5.3.3.9a | 5.3.3.9 Write command complete confirmation | MET | rsp_valid / rsp_status; I end_to_end_with_model_target |
| 5.3.3.9b | 5.3.3.9 Write command complete confirmation | MET | TID match; I reply_matching_and_errors |
| 5.3.3.10a | 5.3.3.10 Write not OK | MET (S) | mem_fail stops further writes; T memory_errors 'stream write hits error' |
| 5.3.3.10b | 5.3.3.10 Write not OK | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.3.3.10c | 5.3.3.10 Write not OK | MET | status 1; T memory_errors |
| 5.3.3.11a | 5.3.3.11 Corrupted write reply | MET | header CRC / type / ILA / instruction / TID checked before a reply is taken; I reply_matching_and_errors |
| 5.3.3.11b | 5.3.3.11 Corrupted write reply | MET (S) | invalid replies counted on stat_unexpected / INI_UNEXPECTED_COUNT with their cause (DROP_CAUSE[11:8]); a reply that never arrives ends in rsp_err[0] timeout |
| 5.3.3.12a | 5.3.3.12 Invalid reply | MET | only packet type 00 is taken as a reply (the clause's 'command/reply bit clear' wording describes every reply; read as the reserved type); I reply_matching_and_errors |
| 5.3.3.12b | 5.3.3.12 Invalid reply | MET (S) | every packet discarded as an invalid or unexpected reply is counted on stat_unexpected / INI_UNEXPECTED_COUNT with its cause (stat_unexpected_cause, DROP_CAUSE[11:8]); errors in the awaited reply are in rsp_err; I reply_matching_and_errors |
| 5.4.1.1a | 5.4.1.1 Fields | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.2a | 5.4.1.2 Target SpaceWire Address field | INFO | as the referenced clause |
| 5.4.1.3a | 5.4.1.3 Target Logical Address field | INFO | as the referenced clause |
| 5.4.1.4a | 5.4.1.4 Protocol Identifier field | INFO | as the referenced clause |
| 5.4.1.5.1a | 5.4.1.5.1 Instruction field format | INFO | as the referenced clause |
| 5.4.1.5.2a | 5.4.1.5.2 Packet type field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.5.3a | 5.4.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.5.3b | 5.4.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.5.3c | 5.4.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.5.3d | 5.4.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.5.4a | 5.4.1.5.4 Reply Address length field | INTEGRATOR | the core sends cmd_ra_words as given; the C driver pads the reply address to the fewest words (sw/rmap_node.c) |
| 5.4.1.6a | 5.4.1.6 Key field | INFO | as the referenced clause |
| 5.4.1.7a | 5.4.1.7 Reply Address field | INFO | as the referenced clause |
| 5.4.1.8a | 5.4.1.8 Initiator Logical Address field | INFO | as the referenced clause |
| 5.4.1.9a | 5.4.1.9 Transaction Identifier field | INFO | as the referenced clause |
| 5.4.1.10a | 5.4.1.10 Extended Address field | INFO | as the referenced clause |
| 5.4.1.10b | 5.4.1.10 Extended Address field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.11a | 5.4.1.11 Address field | INFO | as the referenced clause |
| 5.4.1.11b | 5.4.1.11 Address field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.1.12a | 5.4.1.12 Data Length field | INFO | as the referenced clause |
| 5.4.1.13a | 5.4.1.13 Header CRC | MET | generated over the field as specified; T, I, M ecss_annex_a4_vectors (byte for byte) |
| 5.4.1.14a | 5.4.1.14 EOP character | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.1a | 5.4.2.1 General | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.2a | 5.4.2.2 Format | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.3a | 5.4.2.3 Reply SpW Address | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.3b | 5.4.2.3 Reply SpW Address | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.4a | 5.4.2.4 Initiator Logical Address field | INFO | as the referenced clause |
| 5.4.2.5a | 5.4.2.5 Protocol Identifier field | INFO | as the referenced clause |
| 5.4.2.6a | 5.4.2.6 Instruction field | INFO | as the referenced clause |
| 5.4.2.6b | 5.4.2.6 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.6c | 5.4.2.6 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.6d | 5.4.2.6 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.7a | 5.4.2.7 Status field | INFO | as the referenced clause |
| 5.4.2.7b | 5.4.2.7 Status field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.8a | 5.4.2.8 Target Logical Address field | CHOICE | as 5.3.2.7a |
| 5.4.2.9a | 5.4.2.9 Transaction Identifier field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.10a | 5.4.2.10 Data Length field | INFO | as the referenced clause |
| 5.4.2.10b | 5.4.2.10 Data Length field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.11a | 5.4.2.11 Header CRC field | MET | generated over the field as specified; T, I, M ecss_annex_a4_vectors (byte for byte) |
| 5.4.2.12a | 5.4.2.12 Data field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.2.12b | 5.4.2.12 Data field | CHOICE | a memory error after the reply header ends the reply with EEP (spec Replies); the initiator flags the short reply rsp_err[2] and the C driver discards its data |
| 5.4.2.13a | 5.4.2.13 Data CRC field | MET | data CRC always sent, 0x00 for length 0; initiator requires it (rsp_err[2]); I reply_matching_and_errors |
| 5.4.2.14a | 5.4.2.14 EOP character | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.3.2a | 5.4.3.2 Read Request | MET | cmd_valid descriptor (initiator user request) |
| 5.4.3.2b | 5.4.3.2 Read Request | INTEGRATOR | the command descriptor (cmd_*) and s_wr carry every listed item; the application supplies them |
| 5.4.3.3a | 5.4.3.3 Read command | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.4.3.4.1a | 5.4.3.4.1 Protocol identifier | MET | rmap_rx_demux / target protocol ID check; T protocol_errors 'non-RMAP protocol' |
| 5.4.3.4.2a | 5.4.3.4.2 Incomplete header | MET | T protocol_errors 'truncated header', 'truncated header EEP', 'empty packet', 'empty packet EEP', 'one byte' |
| 5.4.3.4.2b | 5.4.3.4.2 Incomplete header | MET (S) | recorded: stat_drop pulse with stat_drop_cause 2 (EOP; 3 for EEP), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.4.3.4.3a | 5.4.3.4.3 Error End of Packet | MET | eep_post_hdr discard; T protocol_errors 'EEP right after ... header' |
| 5.4.3.4.3b | 5.4.3.4.3 Error End of Packet | MET (S) | recorded: stat_drop pulse with stat_drop_cause 4 (EEP after the header), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.4.3.4.4a | 5.4.3.4.4 Header CRC check | MET | rx_crc check at header end |
| 5.4.3.4.5a | 5.4.3.4.5 Header CRC error | MET | T protocol_errors 'header CRC error' |
| 5.4.3.4.5b | 5.4.3.4.5 Header CRC error | MET | a header CRC error is recorded as such: stat_drop_cause 1, DROP_CAUSE[3:0] (and TGT_DROP_COUNT); T protocol_errors, N target_control_and_auth |
| 5.4.3.4.6a | 5.4.3.4.6 Unused packet type | MET | the instruction is checked before the TLA (hdr_status): a reserved packet type gets a status-2 reply when the reply bit is set (6c), else it is discarded, whatever the TLA; T 'reserved packet type 10/11', 'reserved packet type 10, bad TLA', 'reserved packet type 11, bad TLA, no reply' |
| 5.4.3.4.6b | 5.4.3.4.6 Unused packet type | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.4.6c | 5.4.3.4.6 Unused packet type | CHOICE | status-2 reply sent when the reply bit is set |
| 5.4.3.4.7a | 5.4.3.4.7 Invalid command code | MET | T protocol_errors 'invalid code 0000/0101/0110 (reply bit)' |
| 5.4.3.4.7b | 5.4.3.4.7 Invalid command code | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.4.8a | 5.4.3.4.8 Data characters in read command | MET | S_RD_EOP data char -> 6, read not executed; T 'read with data' |
| 5.4.3.4.8b | 5.4.3.4.8 Data characters in read command | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.4.9a | 5.4.3.4.9 Read data request action | MET | auth_tla, auth_instr, auth_key, auth_ila, auth_tid, auth_ext_addr, auth_addr, auth_len, stable while auth_req is high; TLA and key are also checked in the core (cfg_tla, cfg_key); T authorisation_hook 'hook fields', N target_control_and_auth |
| 5.4.3.5.1a | 5.4.3.5.1 Read operation authorisation | MET | auth_req/auth_ack/auth_ok hook; T authorisation_hook |
| 5.4.3.5.2a | 5.4.3.5.2 Invalid key | MET | cfg_key; T 'bad key' / 'bad key read' / 'rmw bad key' |
| 5.4.3.5.2b | 5.4.3.5.2 Invalid key | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.5.3a | 5.4.3.5.3 Invalid logical address | MET | cfg_tla; T 'bad TLA' / 'rmw bad TLA' |
| 5.4.3.5.3b | 5.4.3.5.3 Invalid logical address | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.5.4a | 5.4.3.5.4 Command rejection | MET | address range and auth_ok = 0 give status 10; T authorisation_hook, 'address beyond ADDR_WIDTH' |
| 5.4.3.5.4b | 5.4.3.5.4 Command rejection | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.6a | 5.4.3.6 Read data | MET | T write_then_read_all_alignments |
| 5.4.3.6b | 5.4.3.6 Read data | CHOICE | as 5.3.3.6.14a |
| 5.4.3.6c | 5.4.3.6 Read data | MET | T write_then_read_all_alignments |
| 5.4.3.7a | 5.4.3.7 Read data indication | MET (S) | stat_done |
| 5.4.3.7b | 5.4.3.7 Read data indication | MET | stat_status = 1; T memory_errors 'read first word error', 'read later word error' |
| 5.4.3.8a | 5.4.3.8 Read reply | MET | T command_variants |
| 5.4.3.8b | 5.4.3.8 Read reply | MET | T command_variants, write_then_read_all_alignments |
| 5.4.3.9a | 5.4.3.9 Read data confirmation | MET | rsp_valid, data on m_rd; I end_to_end_with_model_target |
| 5.4.3.9b | 5.4.3.9 Read data confirmation | MET | TID match |
| 5.4.3.10a | 5.4.3.10 Read not OK | MET (S) | reading stops at the error |
| 5.4.3.10b | 5.4.3.10 Read not OK | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.4.3.10c | 5.4.3.10 Read not OK | MET | option 1: EEP after the data sent; a first-word error gives a status-1 reply with no data; T memory_errors |
| 5.4.3.11a | 5.4.3.11 Read reply header error | MET | r_resv_bad: a read / RMW reply whose reserved byte is not zero is an invalid reply and is discarded, even with good CRCs; the command then times out; I reply_matching_and_errors |
| 5.4.3.11b | 5.4.3.11 Read reply header error | MET (S) | discarded replies are counted on stat_unexpected / INI_UNEXPECTED_COUNT with cause 5 (stat_unexpected_cause, DROP_CAUSE[11:8]); I reply_matching_and_errors |
| 5.4.3.12a | 5.4.3.12 Read reply data error | MET | rmap_node_axil with the C driver: on rsp_err[3:1] the driver zeroes the data already stored and reports 0 bytes (sw/rmap_node.c discard_rx), so no application sees it; D driver_discards_bad_read_data. rmap_node_axil_dma: sw/rmap_dma.c does the same with the DMA buffer (test_dma_node). On the raw m_rd stream (rmap_initiator, external mode) data is streamed before the check and the receiver discards it on rsp_err[3:1] (spec Initiator) |
| 5.4.3.12b | 5.4.3.12 Read reply data error | MET (S) | rsp_err[1..3] and INI_ERROR_COUNT; I reply_matching_and_errors |
| 5.4.3.13a | 5.4.3.13 Invalid reply | MET | as 5.3.3.12a |
| 5.4.3.13b | 5.4.3.13 Invalid reply | MET (S) | every packet discarded as an invalid or unexpected reply is counted on stat_unexpected / INI_UNEXPECTED_COUNT with its cause (stat_unexpected_cause, DROP_CAUSE[11:8]); errors in the awaited reply are in rsp_err; I reply_matching_and_errors |
| 5.5.1.1a | 5.5.1.1 Fields | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.2a | 5.5.1.2 Target SpaceWire Address field | INFO | as the referenced clause |
| 5.5.1.3a | 5.5.1.3 Target Logical Address field | INFO | as the referenced clause |
| 5.5.1.4a | 5.5.1.4 Protocol Identifier field | INFO | as the referenced clause |
| 5.5.1.5.1a | 5.5.1.5.1 Instruction field format | INFO | as the referenced clause |
| 5.5.1.5.2a | 5.5.1.5.2 Packet type field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.5.3a | 5.5.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.5.3b | 5.5.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.5.3c | 5.5.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.5.3d | 5.5.1.5.3 Command field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.5.4a | 5.5.1.5.4 Reply Address length field | INTEGRATOR | the core sends cmd_ra_words as given; the C driver pads the reply address to the fewest words (sw/rmap_node.c) |
| 5.5.1.6a | 5.5.1.6 Key field | INFO | as the referenced clause |
| 5.5.1.7a | 5.5.1.7 Reply Address field | INFO | as the referenced clause |
| 5.5.1.8a | 5.5.1.8 Initiator Logical Address field | INFO | as the referenced clause |
| 5.5.1.9a | 5.5.1.9 Transaction Identifier field | INFO | as the referenced clause |
| 5.5.1.10a | 5.5.1.10 Extended Address field | INFO | as the referenced clause |
| 5.5.1.10b | 5.5.1.10 Extended Address field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.11a | 5.5.1.11 Address field | INFO | as the referenced clause |
| 5.5.1.11b | 5.5.1.11 Address field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.12a | 5.5.1.12 Data Length field | INFO | as the referenced clause |
| 5.5.1.12b | 5.5.1.12 Data Length field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.12c | 5.5.1.12 Data Length field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.12d | 5.5.1.12 Data Length field | INTEGRATOR | the core and the C driver send the length given (negative tests need illegal ones); the application uses 0, 2, 4, 6 or 8 |
| 5.5.1.13a | 5.5.1.13 Header CRC field | MET | generated over the header; I command_encoding, T, M ecss_annex_a4_vectors |
| 5.5.1.14a | 5.5.1.14 Data field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.14b | 5.5.1.14 Data field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.15a | 5.5.1.15 Mask field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.16a | 5.5.1.16 Data CRC field | MET | generated over data and mask; I command_encoding |
| 5.5.1.16b | 5.5.1.16 Data CRC field | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.1.17a | 5.5.1.17 EOP character | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.1a | 5.5.2.1 General | MET | data, or a status with no data |
| 5.5.2.2a | 5.5.2.2 Format | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.3a | 5.5.2.3 Reply SpaceWire Address | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.3b | 5.5.2.3 Reply SpaceWire Address | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.4a | 5.5.2.4 Initiator Logical Address field | INFO | as the referenced clause |
| 5.5.2.5a | 5.5.2.5 Protocol Identifier field | INFO | as the referenced clause |
| 5.5.2.6a | 5.5.2.6 Instruction field | INFO | as the referenced clause |
| 5.5.2.6b | 5.5.2.6 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.6c | 5.5.2.6 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.6d | 5.5.2.6 Instruction field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.7a | 5.5.2.7 Status field | INFO | as the referenced clause |
| 5.5.2.7b | 5.5.2.7 Status field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.8a | 5.5.2.8 Target Logical Address field | CHOICE | as 5.3.2.7a |
| 5.5.2.9a | 5.5.2.9 Transaction Identifier field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.10a | 5.5.2.10 Data Length field | INFO | as the referenced clause |
| 5.5.2.10b | 5.5.2.10 Data Length field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.10c | 5.5.2.10 Data Length field | MET | reply length = command length / 2 |
| 5.5.2.11a | 5.5.2.11 Header CRC field | MET | generated over the reply header; T command_variants |
| 5.5.2.12a | 5.5.2.12 Data field | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.2.13a | 5.5.2.13 Data CRC field | MET | data CRC always sent, also for zero data; T command_variants 'rmw len 0' |
| 5.5.2.14a | 5.5.2.14 EOP character | MET | target reply builder; T command_variants; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.3.2a | 5.5.3.2 Read-modify-write request | MET | cmd_valid descriptor (initiator user request) |
| 5.5.3.2b | 5.5.3.2 Read-modify-write request | INTEGRATOR | the command descriptor (cmd_*) and s_wr carry every listed item; the application supplies them |
| 5.5.3.3a | 5.5.3.3 Read-modify-write command | MET | I command_encoding; T ecss_annex_a4_vectors, I ecss_annex_a4_vectors, M test_annex_a4_vectors |
| 5.5.3.4.1a | 5.5.3.4.1 Protocol identifier | MET | rmap_rx_demux / target protocol ID check; T protocol_errors 'non-RMAP protocol' |
| 5.5.3.4.2a | 5.5.3.4.2 Incomplete header | MET | T protocol_errors 'truncated header', 'truncated header EEP', 'empty packet', 'empty packet EEP', 'one byte' |
| 5.5.3.4.2b | 5.5.3.4.2 Incomplete header | MET (S) | recorded: stat_drop pulse with stat_drop_cause 2 (EOP; 3 for EEP), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.5.3.4.3a | 5.5.3.4.3 Error End of Packet | MET | eep_post_hdr; T 'EEP right after RMW header' |
| 5.5.3.4.3b | 5.5.3.4.3 Error End of Packet | MET (S) | recorded: stat_drop pulse with stat_drop_cause 4 (EEP after the header), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.5.3.4.4a | 5.5.3.4.4 Header CRC check | MET | rx_crc check at header end |
| 5.5.3.4.5a | 5.5.3.4.5 Header CRC error | MET | T protocol_errors 'header CRC error' |
| 5.5.3.4.5b | 5.5.3.4.5 Header CRC error | MET (S) | recorded: stat_drop pulse with stat_drop_cause 1 (header CRC), DROP_CAUSE[3:0] and TGT_DROP_COUNT; T protocol_errors |
| 5.5.3.4.6a | 5.5.3.4.6 Unused packet type | MET | the instruction is checked before the TLA (hdr_status): a reserved packet type gets a status-2 reply when the reply bit is set (6c), else it is discarded, whatever the TLA; T 'reserved packet type 10/11', 'reserved packet type 10, bad TLA', 'reserved packet type 11, bad TLA, no reply' |
| 5.5.3.4.6b | 5.5.3.4.6 Unused packet type | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.4.6c | 5.5.3.4.6 Unused packet type | CHOICE | status-2 reply sent when the reply bit is set |
| 5.5.3.4.7a | 5.5.3.4.7 Invalid command code | MET | T protocol_errors 'invalid code 0000/0101/0110 (reply bit)' |
| 5.5.3.4.7b | 5.5.3.4.7 Invalid command code | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.4.8a | 5.5.3.4.8 Data CRC check | MET | c_defer: data verified before TLA/key/range/auth; T 'rmw bad key, bad data CRC' etc., rmw_checks_before_authorisation |
| 5.5.3.4.9a | 5.5.3.4.9 Read-modify-write data action | MET | cannot occur: lengths above 8 are status 11 and the buffer holds 8 + 8 bytes |
| 5.5.3.4.9b | 5.5.3.4.9 Read-modify-write data action | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.4.10a | 5.5.3.4.10 Data CRC error | MET | T 'rmw bad key, bad data CRC', 'rmw out of range, bad data CRC' |
| 5.5.3.4.10b | 5.5.3.4.10 Data CRC error | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.4.11a | 5.5.3.4.11 Unexpected EOP | MET | S_DATA/S_DCRC EOP -> 5, no AXI access, no authorisation request; T rmw_checks_before_authorisation |
| 5.5.3.4.11b | 5.5.3.4.11 Unexpected EOP | MET (S) | stat_status = 5 |
| 5.5.3.4.12a | 5.5.3.4.12 More data than expected | MET | T 'rmw bad key, too much data' |
| 5.5.3.4.12b | 5.5.3.4.12 More data than expected | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.4.13a | 5.5.3.4.13 Invalid Data Length field | MET | T 'rmw len 3', 'rmw len 10' |
| 5.5.3.4.13b | 5.5.3.4.13 Invalid Data Length field | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.4.14a | 5.5.3.4.14 Error End of Packet | MET | T 'rmw bad key, EEP in data' |
| 5.5.3.4.14b | 5.5.3.4.14 Error End of Packet | MET (S) | stat_status = 7 |
| 5.5.3.4.15a | 5.5.3.4.15 Read-modify-write data request action | MET | auth_tla, auth_instr, auth_key, auth_ila, auth_tid, auth_ext_addr, auth_addr, auth_len, stable while auth_req is high; TLA and key are also checked in the core (cfg_tla, cfg_key); T authorisation_hook 'hook fields', N target_control_and_auth; asked only after the data, mask, data CRC and EOP checks: T rmw_checks_before_authorisation |
| 5.5.3.5.1a | 5.5.3.5.1 Read-modify-write operation authorisation | MET | auth_req/auth_ack/auth_ok hook; T authorisation_hook |
| 5.5.3.5.2a | 5.5.3.5.2 Invalid key | MET | cfg_key; T 'bad key' / 'bad key read' / 'rmw bad key' |
| 5.5.3.5.2b | 5.5.3.5.2 Invalid key | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.5.3a | 5.5.3.5.3 Invalid logical address | MET | cfg_tla; T 'bad TLA' / 'rmw bad TLA' |
| 5.5.3.5.3b | 5.5.3.5.3 Invalid logical address | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.5.4a | 5.5.3.5.4 Command rejection | MET | address range and auth_ok = 0 give status 10; T authorisation_hook, 'address beyond ADDR_WIDTH' |
| 5.5.3.5.4b | 5.5.3.5.4 Command rejection | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.6a | 5.5.3.6 Read data | MET | T command_variants |
| 5.5.3.6b | 5.5.3.6 Read data | MET | incrementing |
| 5.5.3.7a | 5.5.3.7 Write data | CHOICE | new = (data & mask) / (old & ~mask), documented |
| 5.5.3.7b | 5.5.3.7 Write data | MET | same word(s) written back; not atomic against other AXI masters (documented) |
| 5.5.3.8a | 5.5.3.8 Read-modify write data indication | MET (S) | stat_done |
| 5.5.3.8b | 5.5.3.8 Read-modify write data indication | MET (S) | stat_status = 1 |
| 5.5.3.9a | 5.5.3.9 Read-modify-write reply | MET | T command_variants |
| 5.5.3.9b | 5.5.3.9 Read-modify-write reply | MET | old data returned; T command_variants |
| 5.5.3.10a | 5.5.3.10 Read-modify-write complete confirmation | MET | rsp_valid, data on m_rd |
| 5.5.3.10b | 5.5.3.10 Read-modify-write complete confirmation | MET | TID match |
| 5.5.3.11a | 5.5.3.11 Read and Write not OK | MET (S) | stops at the error; words already modified stay modified; T rmw_write_error_after_read |
| 5.5.3.11b | 5.5.3.11 Read and Write not OK | MET (S) | the status code is reported with stat_done / stat_status and TGT_LAST_STATUS, TGT_ERROR_COUNT |
| 5.5.3.11c | 5.5.3.11 Read and Write not OK | MET | the error is known before the reply starts: status-1 reply with Data Length 0 (5.5.2.10b; see inconsistency 4), no data, data CRC and EOP; T memory_errors 'rmw hits error' |
| 5.5.3.12a | 5.5.3.12 Read-modify-write reply header error | MET | r_resv_bad: a read / RMW reply whose reserved byte is not zero is an invalid reply and is discarded, even with good CRCs; the command then times out; I reply_matching_and_errors |
| 5.5.3.12b | 5.5.3.12 Read-modify-write reply header error | MET (S) | discarded replies are counted on stat_unexpected / INI_UNEXPECTED_COUNT with cause 5 (stat_unexpected_cause, DROP_CAUSE[11:8]); I reply_matching_and_errors |
| 5.5.3.13a | 5.5.3.13 Read-modify-write reply data error | MET | as 5.4.3.12a; D driver_discards_bad_read_data 'rmw' |
| 5.5.3.13b | 5.5.3.13 Read-modify-write reply data error | MET (S) | rsp_err[1..3] and INI_ERROR_COUNT; I reply_matching_and_errors (RMW cases) |
| 5.5.3.14a | 5.5.3.14 Invalid reply | MET | as 5.3.3.12a |
| 5.5.3.14b | 5.5.3.14 Invalid reply | MET (S) | every packet discarded as an invalid or unexpected reply is counted on stat_unexpected / INI_UNEXPECTED_COUNT with its cause (stat_unexpected_cause, DROP_CAUSE[11:8]); errors in the awaited reply are in rsp_err; I reply_matching_and_errors |
| 5.6.1a | 5.6.1 Error and status codes | MET | codes 0-7, 9-12 only |
| 5.6.1b | 5.6.1 Error and status codes | MET | status 0 on success |
| 5.6.1c | 5.6.1 Error and status codes | MET | T protocol_errors (every code) |
| 5.6.1d | 5.6.1 Error and status codes | CHOICE | precedence documented (spec Error handling) |
| 5.6.1e | 5.6.1 Error and status codes | CHOICE | status 1 for AXI slave errors, status 10 for addresses outside ADDR_WIDTH or a rejected authorisation (spec Standard interpretation notes) |
| 5.7.1.1a | 5.7.1.1 Types of RMAP node | MET | rmap_initiator, rmap_target, rmap_node |
| 5.7.1.2a | 5.7.1.2 Initiator only node | MET | rmap_initiator |
| 5.7.1.2b | 5.7.1.2 Initiator only node | MET | rmap_initiator discards commands; rmap_node / rmap_node_axil with the target disabled route commands to the initiator, which discards them (rmap_rx_demux tgt_enable); I reply_matching_and_errors, N target_control_and_auth |
| 5.7.1.2c | 5.7.1.2 Initiator only node | MET (S) | a command at the initiator is recorded with cause 4 (stat_unexpected_cause, DROP_CAUSE[11:8]) and counted in INI_UNEXPECTED_COUNT; I reply_matching_and_errors, N target_control_and_auth |
| 5.7.1.3a | 5.7.1.3 Target only node | MET | rmap_target |
| 5.7.1.3b | 5.7.1.3 Target only node | MET | T protocol_errors 'reply packet' |
| 5.7.1.3c | 5.7.1.3 Target only node | MET (S) | a reply at the target is recorded with cause 5 (stat_drop_cause, DROP_CAUSE[3:0]) and counted in TGT_DROP_COUNT; T protocol_errors 'reply packet' |
| 5.7.2a | 5.7.2 Partial implementations | CHOICE | every command type and option is implemented; limits documented: VERIFY_BYTES, ADDR_WIDTH (spec Target) |
| 5.7.2b | 5.7.2 Partial implementations | INTEGRATOR | the auth hook rejects what the application does not support |
| 5.7.2c | 5.7.2 Partial implementations | MET | rejection gives status 10; T authorisation_hook |
| 5.8.2.1a | 5.8.2.1 Target only | MET | see 5.7.1.3 |
| 5.8.2.2a | 5.8.2.2 Initiator only | MET | see 5.7.1.2 (rmap_initiator) |
| 5.8.2.3a | 5.8.2.3 RMAP Write Command | INFO | conformance statement; see verdict |
| 5.8.2.3b | 5.8.2.3 RMAP Write Command | MET | write characteristics table in this document |
| 5.8.2.4a | 5.8.2.4 RMAP Read Command | INFO | conformance statement; see verdict |
| 5.8.2.4b | 5.8.2.4 RMAP Read Command | MET | read characteristics table in this document |
| 5.8.2.5a | 5.8.2.5 RMAP Read-Modify-Write Command | INFO | conformance statement; see verdict |
| 5.8.2.5b | 5.8.2.5 RMAP Read-Modify-Write Command | MET (S) | RMW characteristics table in this document |
