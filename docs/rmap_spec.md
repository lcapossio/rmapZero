# rmapZero — RMAP core specification

Author: Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com - 2026

This document specifies the behaviour of the RMAP (ECSS-E-ST-50-52C, SpaceWire Remote Memory Access Protocol) initiator and target RTL in `rtl/`. Implementation choices where the standard leaves room, and the clauses behind the less obvious behaviours, are listed in [Standard interpretation notes](#standard-interpretation-notes).

## Contents

- [Stream interface](#stream-interface)
- [Packet formats](#packet-formats)
- [Target (`rmap_target`)](#target-rmap_target)
- [Initiator (`rmap_initiator`)](#initiator-rmap_initiator)
- [Node (`rmap_node`, `rmap_rx_demux`, `rmap_tx_arb`)](#node)
- [AXI-Lite node (`rmap_node_axil`)](#axi-lite-node-rmap_node_axil)
- [DMA node (`rmap_node_axil_dma`)](#dma-node-rmap_node_axil_dma)
- [Integration notes](#integration-notes)
- [Standard interpretation notes](#standard-interpretation-notes)

## Stream interface

All SpaceWire-side ports use the N-Char AXI-Stream contract of [spacewire_reloaded](https://github.com/lcapossio/spacewire_reloaded)'s `spw_axi_top`:

| Signal | Meaning |
| --- | --- |
| `tdata[7:0]` | One SpaceWire character per beat: a data byte, or the end-of-packet code on the marker beat. |
| `tlast` | Marks the end-of-packet **marker beat**. It is not a data byte. |
| `tuser[0]` | On the marker beat: `0` = EOP, `1` = EEP. `tdata` is `0x00` (EOP) or `0x01` (EEP). |

A packet of *n* characters is therefore *n* beats with `tlast = 0`, followed by one marker beat. Every RTL block treats the marker beat as the terminator, never as payload.

## Packet formats

Field order on the wire (MSB first for multi-byte fields). The header CRC covers everything from the target logical address (commands) or the initiator logical address (replies) up to the byte before the CRC; the target/reply SpaceWire address bytes in front are not covered.

**Command** (initiator to target):

| Field | Bytes |
| --- | --- |
| Target SpaceWire address (path, consumed by routers) | 0..n |
| Target logical address (TLA) | 1 |
| Protocol identifier = `0x01` | 1 |
| Instruction | 1 |
| Key | 1 |
| Reply address (padded with leading `0x00`) | 0, 4, 8 or 12 |
| Initiator logical address (ILA) | 1 |
| Transaction identifier (TID) | 2 |
| Extended address | 1 |
| Address | 4 |
| Data length | 3 |
| Header CRC | 1 |
| Data (write, RMW: data then mask) | length |
| Data CRC (write, RMW) | 1 |

**Write reply**: reply SpaceWire address, ILA, `0x01`, instruction, status, TLA, TID (2), header CRC.

**Read / RMW reply**: reply SpaceWire address, ILA, `0x01`, instruction, status, TLA, TID (2), reserved `0x00`, data length (3), header CRC, data, data CRC.

**Instruction byte**: `[7:6]` packet type (`01` command, `00` reply, `10`/`11` reserved), `[5]` write, `[4]` verify, `[3]` reply, `[2]` increment, `[1:0]` reply address length in 32-bit words. The reply copies bits `[5:0]` of the command and clears `[7:6]`.

**Command codes** (`[5:2]`): `0010` read single address, `0011` read incrementing, `0111` read-modify-write incrementing, `1000`..`1111` write (verify/reply/increment flags in any combination). All other codes are invalid.

**CRC**: polynomial x^8 + x^2 + x + 1, bits processed LSB first (reflected constant `0xE0`), initial value `0x00`, no final XOR. Running the CRC over a field followed by its CRC byte gives `0x00`. `rtl/rmap_crc8.v` is checked exhaustively (all 65,536 input pairs) against the Python model, which in turn reproduces the published head of the standard's lookup table (`00 91 E3 72 07 96 E4 75 0E 9F ED 7C 09 98 EA 7B`).

## Target (`rmap_target`)

### Interfaces

| Port group | Description |
| --- | --- |
| `s_axis_*` | Command packets in (N-Char). Back-pressured while a command executes or its reply is sent. |
| `m_axis_*` | Reply packets out (N-Char), registered. |
| `cfg_tla`, `cfg_key` | Target logical address and key (quasi-static). |
| `auth_*` | Authorisation hook (below). |
| `m_axi_*` | 32-bit AXI4-Lite master (`MEM_BURST` = 1) or AXI4 master (`MEM_BURST` > 1), `ADDR_WIDTH` address bits, one outstanding access or burst. See [Memory bursts](#memory-bursts). |
| `stat_done`, `stat_status` | Pulse per handled command with its RMAP status code. |
| `stat_drop`, `stat_drop_cause` | Pulse per packet discarded without reply, with its cause (codes under [Error handling](#error-handling)). |

Parameters: `ADDR_WIDTH` (3..40, default 32), `VERIFY_BYTES` (8..64, default 8: verified-write buffer size in bytes; the same buffer holds RMW data and mask), `MEM_BURST` (1, or a power of two from 2 to 256; default 1: longest burst in 32-bit words).

### Memory mapping

The memory address is the 40-bit value `{extended address, address}`. It must fit in `ADDR_WIDTH` bits, and for incrementing accesses `address + bytes` must not exceed 2^`ADDR_WIDTH`; otherwise the command is rejected with status 10.

Data bytes map to 32-bit words with byte strobes. An **incrementing** access walks consecutive byte addresses; each word touched takes one AXI write (partial strobes at unaligned ends) or one AXI read; with bursts, one beat. A **single-address** (non-incrementing) access keeps the word address fixed and walks the byte lanes: byte *i* goes to `(addr & ~3) | ((addr + i) & 3)`. A 32-bit FIFO register at an aligned address therefore receives or supplies whole words, one AXI access per four bytes.

### Memory bursts

With `MEM_BURST` = 1 the port is AXI4-Lite. Each word is a separate access and the packet stream waits for it, so the rate falls with the memory's response time. The burst outputs (`awlen`, `awsize`, `awburst`, `wlast` and the `ar` ones) are constant and may be left open.

With `MEM_BURST` > 1 the port is AXI4, and the target buffers 2 × `MEM_BURST` words so that the stream goes on during the memory access:

- Incrementing reads and incrementing writes without verify use INCR bursts. All other commands (single-address, verified, RMW) stay one word at a time, with bursts of one beat.
- Bursts are aligned to `MEM_BURST` words: each ends at the next multiple of `MEM_BURST` words or at the command's last word (for a write packet that ends early, the last word received whole). None crosses a 4 KiB boundary, and the memory's speed does not change where bursts begin and end.
- A write burst starts when all its words have arrived, or when the packet ends. A read burst starts when the buffer has room for it. No word outside the commanded range is read.
- `WVALID` stays high through a burst, and `RREADY` and `BREADY` are never low while a response is due. There are no IDs, `AxCACHE` or `AxLOCK` outputs (tie them as the interconnect needs), and `RLAST` is not used: beats are counted.
- Every slave the target can reach must accept bursts, or sit behind a bridge that splits them.

Clocks per data byte in simulation, for the data only: the extra clocks of a 1,024-byte transfer over a 256-byte one, so headers, CRCs and start-up are not counted. The stream never stalls, and the memory is always ready and answers after the given number of clocks:

| Memory response | `MEM_BURST` = 1, write / read | 4 | 16 |
| ---: | ---: | ---: | ---: |
| 1 clock | 2.00 / 2.25 | 1.00 / 1.00 | 1.00 / 1.00 |
| 4 clocks | 2.75 / 3.00 | 1.00 / 1.00 | 1.00 / 1.00 |
| 10 clocks | 4.25 / 4.50 | 1.00 / 1.00 | 1.00 / 1.00 |
| 20 clocks | 6.75 / 7.00 | 1.63 / 1.56 | 1.00 / 1.00 |

One clock per byte is the most the 8-bit stream can carry: 100 MB/s at 100 MHz.

### Command execution

| Command | Behaviour |
| --- | --- |
| Write, no verify | Data is written to memory **as it arrives**, before the data CRC is known (with bursts, up to `MEM_BURST` words later). A memory error stops further writes; with bursts, the other words of the failed burst are still offered to the memory. |
| Write, verify | Data (up to `VERIFY_BYTES`) is buffered; memory is written only after the data CRC and EOP have been checked. |
| Read | After the header and the EOP, the first word is read *before* the reply is started, so an error on it can be reported in the reply status. Further words are read while the reply data streams out; with bursts they are read ahead. |
| Read-modify-write | Data and mask (2 × n bytes, n ≤ 4) are buffered; after the EOP each word is read, `new = (data & mask) \| (old & ~mask)` is written, and the reply returns the old data. AXI4-Lite has no locked access, so atomicity with respect to other bus masters is not guaranteed. |

### Error handling

Packets discarded **without reply** (`stat_drop` pulse, cause on `stat_drop_cause`):

| Cause | Condition |
| --- | --- |
| 2 / 3 | The header is truncated by EOP / EEP, or the packet is empty (an EOP / EEP alone). |
| 6 | The protocol identifier is not `0x01` (not an RMAP packet). |
| 5 | The packet type is `00` (a reply arriving at the target, 5.7.1.3). |
| 1 | The header CRC is wrong. |
| 4 | The first character after a good header CRC is an EEP (5.3.3.4.3, 5.4.3.4.3, 5.5.3.4.3), whatever the header checks below would have decided. |

Once the header CRC is good, the status is decided in this order (first match wins; the standard leaves the choice between several applicable codes to the application, 5.6.1d). Header checks for read and write commands:

| Order | Condition | Status |
| --- | --- | --- |
| 1 | Packet type reserved (`10`/`11`) or invalid command code | 2 unused packet type or command code |
| 2 | TLA ≠ `cfg_tla` | 12 invalid target logical address |
| 3 | Key ≠ `cfg_key` | 3 invalid key |
| 4 | Verified write with data length > `VERIFY_BYTES` | 9 verify buffer overrun |
| 5 | Address out of range (see Memory mapping) | 10 not authorised |
| 6 | Authorisation hook returns `auth_ok = 0` | 10 not authorised |

The instruction is checked before the TLA, as in the standard (5.x.3.4 before 5.x.3.5). RMW follows the standard's order (5.5.3.4.8, 5.5.3.4.15): the header checks are only 1 (command code) and the data length (not in {0, 2, 4, 6, 8}: 11 RMW data length error). The data and mask are then received and verified, and the body errors below take precedence. Only after a good data CRC and EOP come the TLA (12), key (3), address range (10) and authorisation hook (10) checks.

A command rejected by a header check is consumed up to its end-of-packet marker without touching memory. Otherwise the body is checked as it arrives:

| Condition | Status |
| --- | --- |
| Read command: a data character instead of EOP after the header | 6 too much data (5.4.3.4.8) |
| Write/RMW: EOP before the data and data CRC are complete | 5 early EOP |
| Write/RMW: EEP in the body after at least one character | 7 EEP |
| Write/RMW: a character after the data CRC instead of EOP | 6 too much data |
| Write/RMW: data CRC wrong | 4 invalid data CRC |
| AXI SLVERR/DECERR on a write, an RMW access or the first read word | 1 general error |

For a non-verified write the data already written before an error stays written; a partially assembled word at an early EOP/EEP is not written. A memory error during a streamed write is reported only if the packet itself was good (packet errors take precedence).

### Replies

A reply is sent when the instruction's reply bit is set (always for reads and RMW, and for any command with the bit set even when its code is invalid). The format follows the instruction's write bit: write reply when set, read reply otherwise.

- The reply SpaceWire address is the command's reply address field with **leading `0x00` bytes removed** (5.1.6c); a non-empty all-zero field gives a single `0x00` (5.1.6d). A reply address length of 0 gives no reply path.
- The TLA field returns the command's TLA field (5.3.2.7 also allows a target to return its own logical address instead).
- A read/RMW reply with a non-zero status has data length 0 and still carries the data CRC byte (`0x00`).
- If an AXI read error happens after the first word, the reply header (status 0, full data length) and the data so far have already been sent; the reply is then terminated with **EEP**, and `stat_status` reports 1. With bursts, words after the failed one may already have been read; they are discarded.

### Authorisation hook

After header checks 1-5 pass (for RMW: after the data has been verified and the TLA, key and range checks pass), `auth_req` rises and the command's header fields are presented, stable while `auth_req` is high: `auth_tla`, `auth_instr`, `auth_key`, `auth_ila`, `auth_tid`, `auth_ext_addr`, `auth_addr` and `auth_len` (5.3.3.4.8, 5.4.3.4.9, 5.5.3.4.15). The user answers with `auth_ack` (any latency, including the same cycle) and `auth_ok`. Tie `auth_ack = auth_req` and `auth_ok = 1` to accept all well-formed commands.

## Initiator (`rmap_initiator`)

### Interfaces

| Port group | Description |
| --- | --- |
| `cmd_*` | Command descriptor, `cmd_valid`/`cmd_ready`. |
| `s_wr_*` | Write data: exactly `cmd_len` bytes for write and RMW codes (RMW: data then mask). No `tlast`. |
| `m_axis_*` | Command packets out (N-Char), registered. |
| `s_axis_*` | Reply packets in (N-Char). Always drained. |
| `m_rd_*` | Reply data out, `tlast` on the last byte. |
| `rsp_*` | Response per command: `rsp_status` (target status), `rsp_err` (initiator-detected errors), `rsp_tid`, `rsp_len` (bytes delivered on `m_rd`). |
| `cfg_timeout` | Reply timeout in clock cycles, `0` = wait forever. |
| `stat_unexpected`, `stat_unexpected_cause` | Pulse per incoming packet discarded because it is not the reply awaited, with its cause (codes below). Errors in the awaited reply, including one drained without delivering data, are reported in `rsp_err`, and a reply abandoned by an abort in `rsp_abort`. |
| `cmd_abort` | Abandon the command in progress (level; ignored while idle or while a response is pending). |
| `rd_abandon` | High while an abort is abandoning the reply data (the response will be aborted). A sink may then accept and drop `m_rd` beats; at any other time every `m_rd` beat belongs to the response. |
| `rsp_abort` | With `rsp_valid`: the command was aborted (`rsp_status`, `rsp_err` and `rsp_len` are 0). |
| `idle` | Nothing in progress: no command, no response pending, no packet being received or delivered. |

Parameter: `MAX_PATH` (1..31, default 8): maximum target SpaceWire address length.

### Command descriptor

- `cmd_code` is the instruction command field `{write, verify, reply, increment}`. It is sent as given (invalid codes can be sent to test targets). A data field is sent when `cmd_code[3]` is set or the code is RMW (`0111`).
- `cmd_path` / `cmd_path_len`: target SpaceWire address, byte 0 (`[7:0]`) first.
- `cmd_ra` / `cmd_ra_words`: reply address field, `4 × cmd_ra_words` bytes, byte 0 first, sent as given — pad with leading `0x00`.
- `cmd_tla`, `cmd_key`, `cmd_ila`, `cmd_tid`, `cmd_ext`, `cmd_addr`, `cmd_len`: header fields.

### Transaction flow

One command is outstanding at a time. The next descriptor is accepted only after the previous response has been taken.

- **No reply bit**: the command completes when its EOP has been sent (`rsp_status = 0`, `rsp_err = 0`, `rsp_len = 0`).
- **Reply bit**: the initiator waits for a reply that has a good header CRC, packet type `00`, a zero reserved byte (read and RMW replies, 5.4.3.11, 5.5.3.12), and an ILA, instruction (`[5:0]`) and TID equal to the command's. The reply TLA is not compared, because a target may return its own logical address rather than the command's TLA (5.3.2.7). Any other packet is discarded and counted on `stat_unexpected`, including replies that arrive after a timeout. Use distinct TIDs for successive commands, so that a late reply to a timed-out command cannot be taken as the reply to the next one.
- **Timeout**: the `cfg_timeout` counter starts when the command's EOP has been accepted on `m_axis`, and stops for good once a matching reply header has been received. A reply header that matches in the expiry cycle wins, and exactly one response is given per command.
- Read/RMW reply data streams to `m_rd` as it arrives: exactly `rsp_len` bytes with `tlast` on the last. If the reply is cut short by EOP/EEP, the missing bytes are padded with `0x00`, so `m_rd` framing stays consistent. The data CRC and the end of packet are checked after the data has been delivered, so the `m_rd` receiver must hold the data until the response and discard it when `rsp_err[3:1]` is not zero (5.4.3.12, 5.5.3.13). The PIO path with the C driver does this (see [Running a command](#running-a-command-pio)).
- A read/RMW reply must carry its data CRC byte, also for zero length (5.4.2.13); a reply ending without it is reported as truncated (`rsp_err[2]`).
- `rsp_valid` rises after the last `m_rd` beat has been accepted.
- **Abort** (`cmd_abort`): a command packet still being sent is ended with an EEP. Further `s_wr` bytes are not taken. A reply wait ends at once. A reply being received is consumed and dropped. No further `m_rd` beats are sent, but those already delivered (possibly the whole data, if the abort lands before the data CRC) belong to an aborted command and must be discarded. Each case gives one response with `rsp_abort = 1`. A response already committed wins: reply complete, timeout, or the EOP of a no-reply command presented on `m_axis` (a presented beat cannot be withdrawn, so that command will be executed and completes normally). For the full semantics, see [Abort](#abort) under the AXI-Lite node.

`rsp_err` bits:

| Bit | Meaning |
| --- | --- |
| 0 | Timeout: no matching reply header within `cfg_timeout` cycles of the command EOP being accepted. |
| 1 | Data CRC error (data was delivered; discard it). |
| 2 | Reply truncated by EOP/EEP (data padded). |
| 3 | Reply too long: data length larger than requested (no data delivered), or characters after the data CRC (data delivered; discard it). |

`stat_unexpected_cause` codes:

| Cause | Packet discarded |
| --- | --- |
| 1 | Header CRC error. |
| 2 / 3 | Incomplete header ended by EOP / EEP. |
| 4 | A command (packet type `01`) received by the initiator (5.7.1.2). |
| 5 | Invalid reply: reserved packet type (`10`/`11`), or a read/RMW reply whose reserved byte is not zero (5.4.3.11, 5.5.3.12). |
| 6 | A reply that matches no outstanding command (wrong ILA, instruction or TID; nothing outstanding; after a timeout). |
| 7 | Protocol identifier not `0x01`. |

## Node

`rmap_node` puts an initiator and a target on one SpaceWire link:

```
            +--------------+   commands   +--------------+
 s_axis --->| rmap_rx_demux|------------->| rmap_target  |---> m_axi (AXI4-Lite)
 (from SpW) |              |   replies    +--------------+
            |              |---------+          | replies
            |              | other   |          v
            +--------------+--> m_oth|   +--------------+
                                     |   | rmap_tx_arb  |---> m_axis (to SpW)
 cmd/s_wr ---> +----------------+    |   |  round robin |
 m_rd/rsp <--- | rmap_initiator |<---+   |  per packet  |
               |                |------->|              |<--- s_oth
               +----------------+commands+--------------+
```

- **`rmap_rx_demux`** buffers the first three characters of each packet (TLA/ILA, protocol identifier, instruction), then replays them and passes the rest through to: the initiator (protocol `0x01`, packet type `00`), the target (protocol `0x01`, packet type `01`/`10`/`11`), or `m_oth` (any other protocol, or packets shorter than three characters). Cost: three idle cycles per packet.
- **`tgt_enable`** low makes the node an initiator-only node (5.7.1.2): RMAP commands go to the initiator too, which discards them (`stat_unexpected_cause` 4) without a reply. The destination is chosen at the third character, so a packet already routed keeps its destination.
- **`rmap_tx_arb`** merges target replies, initiator commands and `s_oth` per packet, round robin; a source keeps the grant until its marker beat has been transferred. One arbitration cycle between packets.
- Unused non-RMAP ports: tie `m_oth_tready = 1` (packets dropped) and `s_oth_tvalid = 0`.
- **`hold`** stops new work from starting. The demux accepts no new incoming packet, and the arbiter grants no new `s_oth` packet. Packets in progress finish, and so do the target's replies to commands already accepted. It is used for a quiescent soft reset; tie it low otherwise. No character is accepted while `rst` is high.
- **Status**: `ini_abort` / `rsp_abort` are the initiator's abort ports. `tgt_stat_drop_cause` and `ini_stat_unexpected_cause` are the cores' drop causes. `tgt_idle` means the target has no packet in progress. `node_idle` means the initiator, the target, the demux and the arbiter are all idle.

## AXI-Lite node (`rmap_node_axil`)

`rmap_node_axil` wraps `rmap_node` with an AXI4-Lite register block (`rmap_axil_regs`). Software uses it to configure the target and run initiator commands. The command data path is selected at elaboration:

- **PIO** (`PIO_ENABLE = 1`, default): write and read data go through two register-accessed FIFOs (`rmap_pio`, built on `rmap_sync_fifo`).
- **External** (`PIO_ENABLE = 0`): write data comes in on `s_wr_*` and read data leaves on `m_rd_*` (8-bit AXI-Stream, same contract as the initiator's ports). This is the attachment point for a data mover.

`rmap_node_axil` itself has no DMA and `CAP0.DMA` reads 0. [`rmap_node_axil_dma`](#dma-node-rmap_node_axil_dma) is this core in external mode with a DMA attached.

The core uses a single clock, and every register and FIFO resets synchronously on `rst`. `rmap_sync_fifo` (FWFT, inferred memory) is the place to substitute a vendor FIFO.

Parameters:

| Parameter | Default | Description |
| --- | --- | --- |
| `ADDR_WIDTH` | 32 | Target AXI address width (3..40). |
| `VERIFY_BYTES` | 8 | Target verify buffer (8..64). |
| `MEM_BURST` | 1 | Longest burst of the target's memory master, in words: 1 = AXI4-Lite, 2..256 (power of two) = AXI4. See [Memory bursts](#memory-bursts). |
| `MAX_PATH` | 8 | Initiator path bytes (1..31). |
| `PIO_ENABLE` | 1 | 1 = PIO FIFOs, 0 = external `s_wr` / `m_rd`. |
| `PIO_DEPTH_LOG2` | 6 | PIO FIFO depth: `2^n` 32-bit entries per direction. |
| `DMA_PRESENT` | 0 | Set by `rmap_node_axil_dma`, not for other use: enables CAP0.DMA, STATUS.DMA_BUSY and the START interlock on `ext_busy`. The `ext_*` ports serve its adapter; otherwise tie `ext_busy` to 0 and leave the outputs open. |

Other ports: `irq` (level, registered); `s_axis_*` / `m_axis_*` (link); `m_oth_*` / `s_oth_*` (non-RMAP packets, as in `rmap_node`); `auth_*` (external authorisation with the full header fields, mode 1 only); `m_axi_*` (target memory master).

### Register interface

- 256-byte aperture on an 8-bit address. Registers are 32-bit little-endian and word decoded; the low two address bits are ignored.
- Every response is OKAY. Unmapped offsets read 0 and ignore writes.
- Write strobes apply to every writable field, W1C mask and action bit.
- AW and W are accepted independently, in either order. One write and one read are handled at a time, and each access has exactly one side effect. `BVALID` / `RVALID` are registered and held until accepted.
- A read of `RXDATA` pops the FIFO once, when AR is accepted, even if R is then stalled.

### Register map

| Offset | Name | Access | Fields |
| --- | --- | --- | --- |
| 0x00 | CORE_ID | RO | `0x524D4150` ("RMAP"). |
| 0x04 | VERSION | RO | `0x00010200` (1.2.0, `{major[31:16], minor[15:8], patch[7:0]}`). |
| 0x08 | CONTROL | RW | [0] CORE_RST, [1] INI_ENABLE, [2] TGT_ENABLE, [3] AUTO_TID. Reset 0. |
| 0x0C | STATUS | RO | [0] BUSY, [1] DONE, [2] START_READY, [3] TGT_IDLE, [4] AUTH_PENDING, [5] TX_FULL, [6] RX_AVAILABLE, [7] RECOVERING (abort in progress), [8] QUIESCENT (node idle, not busy), [9] CORE_RST (reset active), [10] DMA_BUSY (DMA node: packets of the last command are still moving between the cores; START is refused). |
| 0x10 | IRQ_ENABLE | RW | [8:0], one per IRQ_STATUS bit. |
| 0x14 | IRQ_STATUS | W1C / RO | Sticky, W1C: [0] DONE, [1] INI_ERR, [2] INI_UNEXP, [3] TGT_DONE, [4] TGT_ERR, [5] TGT_DROP. Live, read-only: [6] CSR_ERR (CSR_ERROR ≠ 0), [7] RX_AVAIL, [8] TX_SPACE. |
| 0x18 | CSR_ERROR | W1C | Sticky software-error flags, see below. |
| 0x1C | TGT_CFG | RW | [7:0] TLA (reset `0xFE`), [15:8] KEY, [17:16] AUTH_MODE. |
| 0x20 | TIMEOUT | RW | Initiator reply timeout in clock cycles, 0 = none. |
| 0x24 | ACTION | WO | [0] START, [1] ABORT, [2] FIFO_CLEAR, [3] STATS_CLEAR. Reads 0. |
| 0x28 | CAP0 | RO | [0] PIO, [1] EXT, [2] ABORT (1), [3] DMA (1 in `rmap_node_axil_dma`), [12:8] MAX_PATH, [22:16] VERIFY_BYTES, [29:24] ADDR_WIDTH. |
| 0x2C | CAP1 | RO | [15:0] TX FIFO depth, [31:16] RX FIFO depth (entries; 0 in external mode). |
| 0x30 | TX_LEVEL | RO | [15:0] entries, [31:16] bytes not yet sent. |
| 0x34 | RX_LEVEL | RO | [15:0] entries, [31:16] bytes. |
| 0x38 | TXDATA | WO | Push one entry: the strobed bytes, in ascending lane order. |
| 0x3C | RXDATA | RO | Pop the head entry (bytes little-endian, first byte in [7:0]). |
| 0x40 | CMD_ADDR | RW | Address [31:0]. |
| 0x44 | CMD_LEN | RW | Data length [23:0]. |
| 0x48 | CMD_META0 | RW | [7:0] TLA, [15:8] KEY, [23:16] ILA, [27:24] command code `{write, verify, reply, increment}`. |
| 0x4C | CMD_META1 | RW | [15:0] TID, [23:16] extended address, [28:24] path length, [30:29] reply address words. |
| 0x50 | RXHEAD | RO | [31] valid, [3] last (final entry of the reply data), [2:0] byte count (1..4) of the head entry. |
| 0x54 | TGT_LAST_STATUS | RO | [7:0] status of the last target command, [8] valid. |
| 0x58 | ACTIVE_TID | RO | TID of the command last started. |
| 0x5C | DROP_CAUSE | RO | Cause of the last packet discarded without a reply, 0 = none: [3:0] target drop, [11:8] initiator unexpected packet (codes below). |
| 0x60–0x7C | CMD_PATH0..7 | RW | Path bytes, byte 0 in [7:0] of 0x60. Only `MAX_PATH` bytes exist; the rest read 0. |
| 0x80–0x88 | CMD_RA0..2 | RW | Reply address bytes, byte 0 in [7:0] of 0x80 (sent as given; pad with leading `0x00`). |
| 0x90 | RSP_STATUS | RO | [7:0] status, [11:8] initiator error (`rsp_err`), [16] aborted. |
| 0x94 | RSP_TID | RO | [15:0]. |
| 0x98 | RSP_LEN | RO | [23:0] reply data bytes delivered. |
| 0xA0 | INI_DONE_COUNT | RO | Responses latched. |
| 0xA4 | INI_ERROR_COUNT | RO | Responses with a nonzero status or error, or aborted. |
| 0xA8 | INI_UNEXPECTED_COUNT | RO | Incoming packets discarded by the initiator. |
| 0xAC | TGT_DONE_COUNT | RO | Target commands completed. |
| 0xB0 | TGT_DROP_COUNT | RO | Packets dropped by the target. |
| 0xB4 | TGT_ERROR_COUNT | RO | Target commands completed with a nonzero status. |

The counters are 32 bits wide and wrap. ACTION.STATS_CLEAR zeroes them, TGT_LAST_STATUS.valid and DROP_CAUSE; an event in the same cycle counts as 1 (and sets its cause).

DROP_CAUSE codes, the same as the cores' `stat_drop_cause` and `stat_unexpected_cause` outputs:

| Code | Target (TGT) | Initiator (INI) |
| --- | --- | --- |
| 1 | Header CRC error | Header CRC error |
| 2 | Incomplete header, or empty packet, ended by EOP | Incomplete header, or empty packet, ended by EOP |
| 3 | Incomplete header, or empty packet, ended by EEP | Incomplete header, or empty packet, ended by EEP |
| 4 | EEP immediately after the header | Command received by the initiator |
| 5 | Reply received by the target | Invalid reply: reserved packet type, or reserved header byte not zero |
| 6 | Protocol identifier is not RMAP | Reply matching no outstanding command |
| 7 | - | Protocol identifier is not RMAP |

`irq = |(IRQ_STATUS & IRQ_ENABLE)`, registered. When a W1C write and a new event land in the same cycle, the new event wins.

CSR_ERROR bits (each sets on the offending access, which otherwise has no effect unless stated):

| Bit | Name | Cause |
| --- | --- | --- |
| 0 | START | START refused: START_READY low or descriptor rejected. |
| 1 | DESC | START refused because of the descriptor: path length above `MAX_PATH`, or more TX bytes preloaded than the command needs. |
| 2 | BUSY | Write to the descriptor, TIMEOUT or FIFO_CLEAR while BUSY. |
| 3 | TXOVF | TXDATA write with the TX FIFO full. |
| 4 | TXEXC | TXDATA write while BUSY that would exceed the command's data length. |
| 5 | RXUND | RXDATA read with the RX FIFO empty (reads 0). |
| 6 | LOCKED | TGT_CFG write while the target is enabled or not idle. |
| 7 | VALUE | TGT_CFG write with AUTH_MODE 2 or 3, or ACTION with more than one of START / ABORT / FIFO_CLEAR. |
| 8 | RST | CORE_RST set while an initiator command is in progress (the whole CONTROL write is ignored). |

A refused ACTION (VALUE, START or BUSY) has no effect at all: a STATS_CLEAR in the same write is not executed.

### Running a command (PIO)

1. Set TGT_CFG, TIMEOUT and CONTROL (INI_ENABLE and, for the target, TGT_ENABLE).
2. Write the descriptor: CMD_ADDR, CMD_LEN, CMD_META0, CMD_META1, CMD_PATH*, CMD_RA*.
3. For write and RMW codes (RMW: data then mask), push up to the FIFO capacity of data on TXDATA. The capacity is `CAP1[15:0]` entries plus one byte held in the output stage. Each write carries 1–4 bytes, chosen by its strobes, in ascending lane order.
4. ACTION.START. It is accepted when START_READY is set and the descriptor is valid. START_READY means INI_ENABLE is set, the core is not BUSY, DONE is clear, no CORE_RST is requested, and in PIO mode the RX FIFO and packer are empty. On acceptance BUSY rises and the descriptor and TIMEOUT freeze. With AUTO_TID, the TID in CMD_META1 increments once the initiator has taken the descriptor.
5. While BUSY, push the rest of the write data (IRQ_STATUS.TX_SPACE means there is room and data is still owed), and **drain RXDATA as it arrives**. Read data is streamed, so a reply longer than the RX FIFO completes only if software keeps popping. Read RXHEAD for the byte count of the head entry; the entry flagged `last` ends the reply data.
6. On completion the response is latched into RSP_*, BUSY drops and DONE (IRQ_STATUS[0]) sets. RSP_LEN equals the bytes delivered. Treat read data as provisional until then: discard it if `rsp_err[1]` (data CRC), `rsp_err[2]` (truncated) or `rsp_err[3]` (too long) is set. The C driver (`sw/rmap_node.c`) does this: it zeroes the bytes already stored and reports a read count of 0. Clear DONE (W1C) before the next START.

ACTION.FIFO_CLEAR empties both FIFOs while idle. In external mode the steps are the same, except that data moves on `s_wr` / `m_rd` and the PIO registers are inert: TXDATA writes are ignored, and RXDATA, RXHEAD and the levels read 0.

### Abort

ACTION.ABORT while BUSY asks the initiator to abandon the command cooperatively; the initiator is not reset. STATUS.RECOVERING is high until the response is latched.

- **Command still being sent**: the packet is ended at once with an EEP, and the command completes as aborted. Once the EOP has been presented the packet is complete. A no-reply command then completes normally; for a reply command, the reply wait is abandoned as below.
- **Waiting for the reply**: the command completes as aborted. A reply that arrives later is discarded as unexpected.
- **Reply being received**: the rest of the reply is consumed and dropped, and the command completes as aborted.
- **Race**: if the initiator has already committed its response when the abort reaches it, the normal response is latched and `RSP_STATUS.aborted` reads 0. Committed means the reply is complete, the timeout expired, or a no-reply EOP is presented. Software must check the flag rather than assume the abort took effect. A completed reply is delivered in full, so **keep draining RXDATA after ABORT until DONE**.

Each command gets exactly one response. An aborted one has `RSP_STATUS = 1 << 16` (status, error and RSP_LEN are 0) and also counts as an INI error. Both PIO FIFOs are cleared in the cycle the aborted response is latched. As with ACTION.FIFO_CLEAR, a TXDATA write committed in that cycle is discarded with the FIFO and not counted. While the initiator abandons the reply data, read bytes still arriving are accepted and dropped, so the abort completes even with the RX FIFO full. In external mode, a `m_rd` beat already presented is held until it is taken.

### Target control

- **TGT_ENABLE = 0**: the node is an initiator-only node (5.7.1.2). Incoming commands are discarded by the initiator without a reply and counted as unexpected (INI_UNEXPECTED_COUNT, DROP_CAUSE initiator cause 4), so a remote initiator sees a timeout. A command the target had already accepted when TGT_ENABLE was cleared is rejected at authorisation with status 10. Packets keep being consumed.
- **AUTH_MODE 0**: everything is accepted.
- **AUTH_MODE 1**: the `auth_req` / `auth_ack` / `auth_ok` ports decide, with the same contract as `rmap_target`. `auth_req` is visible only in mode 1 with the target enabled. If the target is disabled while a request is outstanding, `auth_req` drops and the command is rejected without waiting for an ack.
- **Writes to TGT_CFG** are accepted only while the target is disabled and idle. Otherwise the write is refused with CSR_ERROR.LOCKED. Disable the target, wait for STATUS.TGT_IDLE, then reconfigure.
- STATUS.AUTH_PENDING mirrors `auth_req`. TGT_LAST_STATUS and the TGT_* events report completed commands.

### Soft reset (CONTROL.CORE_RST)

CORE_RST resets the node and both FIFOs. The registers keep their values: configuration, descriptor, response mailbox and counters.

- Setting it while an initiator command is in progress is refused (CSR_ERROR.RST), and the whole CONTROL write is ignored. Abort the command first.
- Otherwise the request is pending. New incoming packets are held off at the packet boundary (the link sees back-pressure), and no new `s_oth` packet is started. Packets already in progress finish, including outstanding authorisations, AXI accesses and the target's replies. START is refused and TXDATA writes are ignored from the moment CORE_RST is written (nothing is pushed and no CSR_ERROR bit is set).
- Once the node is quiescent, the reset asserts: STATUS.CORE_RST is set and DONE is cleared.
- Writing CORE_RST = 0 releases it, and held packets are then processed normally.

## DMA node (`rmap_node_axil_dma`)

`rmap_node_axil_dma` is `rmap_node_axil` in external mode with the axidmaZero Lite DMA (`third_party/axidmaZero`, direct tier) moving the initiator's data, for high-rate transfers:

```
 s_axil ---> +----------------+  s_wr   +----------------+         +------------+
 SpaceWire   | rmap_node_axil |<--------| rmap_dma_adapt |<--------| axidmaZero |---> m_dma (AXI4)
 streams <-->|                |-------->|                |-------->|    Lite    |<--- s_dma (AXI4-Lite)
 m_axi  <--- +----------------+  m_rd   +----------------+         +------------+
```

The RMAP target does not use the DMA: it has its own memory master, `m_axi`.

| Parameter | Default | Description |
| --- | --- | --- |
| `DMA_MAX_LEN` | 4096 | Most data bytes per command, a multiple of 4 up to 65532. Write data is buffered whole before it is sent, so this sets the block RAM. |
| `DMA_MAX_BURST` | 16 | AXI4 burst length in beats (4, 8, 16, 32). |
| `DMA_OUTSTANDING` | 1 | AXI4 bursts in flight per direction (1, 2, 4). |
| `CLK_HZ` | 100000000 | Clock frequency, for the DMA's interrupt timer. |

`ADDR_WIDTH`, `VERIFY_BYTES`, `MEM_BURST` and `MAX_PATH` are as in `rmap_node_axil`. The DMA's registers have their own 64 KB slave port, `s_dma`, and interrupt, `dma_irq` (register map: axidmaZero's `docs/abi_lite.md`). DMA addresses are 32 bits and buffers are 4-byte aligned. The axidmaZero headers must be on the include path (`python build.py dma-headers`).

Running a command (`sw/rmap_dma.c` does all of this):

1. Write the descriptor and ACTION.START as in external mode.
2. For write and RMW codes submit CMD_LEN bytes on the TX channel; for read and RMW codes submit a buffer on the RX channel, sized for the reply data rounded up to 4 bytes.
3. After DONE, wait for STATUS.DMA_BUSY = 0. Then every packet between the two cores has ended, and an RX buffer the DMA has not touched will not be touched.
4. Take the DMA completions. The RX status is BAD when the reply data must be discarded (data CRC, truncation, excess data, abort). When no reply data came, stop and reset the RX channel to take the buffer back.

`rmap_dma_adapt` sits between the streams. When a command ends early (abort, error reply), it takes the rest of the TX packet from the DMA and drops it; when reply data ends early, it closes the RX packet and marks it bad. While that is going on STATUS.DMA_BUSY is 1 and START is refused, so the tail of one command never reaches the next.

After a DMA bus fault the command must be aborted and the faulted channel reset; if DMA_BUSY is still 1 then, CONTROL.CORE_RST clears it.

## Integration notes

- **RMW atomicity.** The RMW read and write are two AXI4-Lite transactions, one per word touched. AXI4-Lite has no locked access, so an RMW is atomic only if no other master can reach the same slave between them (true when the target is the slave's only master).
- **Non-verified writes** go to memory as the data arrives, before the data CRC is checked. Use the verify bit for registers where a corrupted write must not land.
- **Initiator read data** goes out on `m_rd` before the data CRC and the end of packet are checked. Treat it as provisional until the response: discard it if `rsp_err[3:1]` is not zero (5.4.3.12, 5.5.3.13). The C driver does this for the PIO path; `sw/rmap_dma.c` does it for the DMA node; a data mover of your own on the external stream must do the same.
- **Blocking points.** The target waits without limit for the rest of a packet, for `auth_ack`, and for AXI responses. The initiator waits without limit for `s_wr` bytes and output back-pressure; `cmd_abort` (ACTION.ABORT) ends either wait, and the reply wait also has a timeout (`cfg_timeout`). The SpaceWire link layer is expected to end a packet cut by a link failure with EEP. If an AXI slave can hang, put a timeout or error-response bridge in front of it.
- **Reset** is synchronous and active high on `rst` for every block.
- **Narrow writes to TXDATA.** A TXDATA write pushes exactly the strobed bytes, and the command needs exactly its data length. Software with a 1 to 3-byte tail (the C driver in `sw/` uses 8- and 16-bit stores) relies on the interconnect keeping WSTRB for narrow writes; an AXI-Lite path that widens them to full words would push extra bytes (CSR_ERROR.TXEXC).

## Standard interpretation notes

These notes record how this core reads the standard; they are not a certification, and the core is not certified. All references are to ECSS-E-ST-50-52C (5 February 2010). The points below were first written from secondary sources while the ECSS site was down, and have since been checked against the standard's text. The requirement-by-requirement assessment, with the open findings and the product characteristics tables, is in [rmap_compliance.md](rmap_compliance.md).

1. **Reply address.** Leading `0x00` bytes are stripped (5.1.6c), and a non-empty all-zero field gives a single `0x00` (5.1.6d). The Table 5-3 examples are unit tests (`tests/test_model.py`).
2. **Error read/RMW reply.** Data length 0, followed by the data CRC byte `0x00` (5.4.2.13); the initiator flags a reply without it as truncated.
3. **RMW data lengths.** {0, 2, 4, 6, 8}; 0 is legal (Table 5-4, status 11).
4. **Status precedence.** Application dependent when several codes apply (5.6.1d). RMW follows the order the standard describes: data checks before authorisation (5.5.3.4.8, 5.5.3.4.15).
5. **Read command followed by data.** Status 6, too much data (5.4.3.4.8).
6. **EEP.** An EEP immediately after the header CRC discards the packet without a reply (5.3.3.4.3, 5.4.3.4.3, 5.5.3.4.3). A later EEP in a write/RMW body gives status 7.
7. **Memory access errors.** Status 1 (general error); a read error after the reply header ends the reply with EEP (5.4.3.10c option 1). An RMW error reply has Data Length 0 and no data, the length of the data returned (5.5.2.10b, a requirement); the informative note to 5.5.3.11c says the Data Length holds the amount requested.
8. **Reply TLA.** The target returns the command's TLA; the initiator accepts any TLA (5.3.2.7).
9. **CRC and packet formats.** Besides the table head, all four Annex A.4 command/reply pairs are literal test vectors (`tests/ecss_vectors.py`). The Python model, `rmap_target` and `rmap_initiator` reproduce them byte for byte.
10. **Instruction before TLA.** A command with a reserved packet type or an invalid command code gets status 2 even when its TLA is also wrong (the instruction checks, 5.x.3.4, come before the TLA check, 5.x.3.5).
11. **Reply reserved byte.** A read/RMW reply whose reserved header byte is not zero is an invalid reply: the initiator discards it (5.4.3.11, 5.5.3.12) and the command times out.
12. **Error information.** Every packet discarded without a reply has a recorded cause: at the target `stat_drop_cause`; at the initiator `stat_unexpected_cause` for a packet that is not the reply awaited, and the response (`rsp_err`, `rsp_abort`) for the awaited reply; register DROP_CAUSE holds the last `stat_drop_cause` and `stat_unexpected_cause`. Every executed command has its status (5.3.3.4.2b and the other "error information" items). An empty packet (an EOP or EEP alone) counts as an incomplete header (cause 2 or 3) at both cores; in `rmap_node` the demultiplexer passes packets shorter than three bytes to `m_oth`, so neither core sees one there.
13. **Initiator-only node.** With TGT_ENABLE = 0 the node discards incoming commands (5.7.1.2); a target-only use simply leaves the initiator idle, and its replies arriving at the target are discarded (5.7.1.3).
14. **Protocol identifier (ECSS-E-ST-50-51C).** Only identifier 0x01 is RMAP. `rmap_target` and `rmap_initiator` discard every other identifier, including 0x00 (extended identifiers are not supported, 5.2.3b) and the reserved 0xFF; `rmap_node` passes them to `m_oth`, so the application must discard those it does not support (5.2.4a), e.g. by tying `m_oth_tready` high.
