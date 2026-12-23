# rmapZero user guide

Author: Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com - 2026

How to build, test and use the cores. Their exact behaviour and the register map are in [rmap_spec.md](rmap_spec.md).

## Contents

- [Features in detail](#features-in-detail)
- [Modules](#modules)
- [Repository layout](#repository-layout)
- [Tools and commands](#tools-and-commands)
- [Using the cores](#using-the-cores)

## Features in detail

- **RMAP target**: read (single address and incrementing), write (single/incrementing, with or without verify, with or without reply) and read-modify-write. Non-verified writes stream to memory as the data arrives; verified writes and RMW are buffered and only touch memory after the data CRC and EOP check.
- **Full target error handling**: all RMAP status codes (1-7, 9-12), silent discard of corrupt or non-RMAP headers with the cause recorded, reply address leading-zero stripping, 12-byte reply addresses.
- **AXI4-Lite or AXI4 master** on the target ([`MEM_BURST`](rmap_spec.md#memory-bursts)), 32-bit data, 3- to 40-bit address (the 8-bit extended address plus the 32-bit address), byte-lane strobes for unaligned and odd-length accesses. Single-address accesses walk the byte lanes of one fixed word, which suits 32-bit FIFO registers.
- **Authorisation hook**: a request/acknowledge port, with every header field (TLA, instruction, key, ILA, TID, address, length), lets user logic accept or reject each well-formed command (status 10).
- **RMAP initiator**: any command code, target SpaceWire address up to 31 bytes, reply address up to 12 bytes; reply matching on ILA, instruction and transaction ID, with invalid replies (reserved packet type or reserved byte) discarded; programmable reply timeout, started when the command EOP leaves; reply data streamed out with consistent framing, and detection of reply CRC, truncation and length errors; the cause of every discarded packet recorded.
- **RMAP node**: initiator and target on one link, with a packet demultiplexer (commands to the target, replies to the initiator, other protocols to a user port) and a packet-level round-robin transmit arbiter. With the target disabled the node is an initiator-only node.
- **AXI4-Lite register interface** (`rmap_node_axil`): target logical address, key, enable and authorisation mode; initiator command descriptor, START, response mailbox and reply timeout; payload through 32-bit PIO FIFOs (default) or external byte streams for a data mover; cooperative ABORT; a quiescent soft reset; counters, sticky events and one interrupt.
- **DMA for high-rate transfers** (`rmap_node_axil_dma`): the same node with [axidmaZero](https://github.com/lcapossio/axidmaZero)'s Lite DMA moving the initiator's write and read data in AXI4 bursts, up to 64 KB per command. A separate top level, so a node that only answers commands or moves little data does not carry it.
- **C driver** (`sw/`): bare-metal C99 driver for `rmap_node_axil` (probe, target configuration, blocking or polled/interrupt-driven commands with PIO data, read data discarded on a reply error, abort, soft reset, counters and drop causes) and a register header generated from one Python description that the RTL, the specification and the test benches are checked against; `rmap_dma.c` runs commands with DMA data. About 2.5 KB of code on RV32I (VexRiscv, gcc -O2).
- **Vendor neutral**: plain Verilog-2001, synchronous active-high reset, no vendor primitives, no RAM macros.
- **Verified**: a cocotb regression against a Python reference model of the protocol, with randomised traffic, back-pressure on every stream and bus, AXI error injection, and the standard's Annex A.4 packets as literal vectors, interoperability checks against two RMAP implementations written independently (byte for byte against packets built by [gen740/spw_rmap](https://github.com/gen740/spw_rmap), and in simulation against the [OpenRMAP](https://github.com/open-space-hdl/openrmap) VHDL target and initiator), an end-to-end simulation over two SpaceWire Reloaded link cores on independent clocks, and the C driver co-simulated against the RTL. Lint with Icarus Verilog and Verilator `-Wall`, the driver compiled with `-Wall -Wextra -Wpedantic -Wconversion -Werror`; GitHub Actions CI.

## Modules

```
            +--------------+   commands   +--------------+
 s_axis --->| rmap_rx_demux|------------->| rmap_target  |---> m_axi (AXI4-Lite or AXI4)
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

| Module | Function |
| --- | --- |
| `rmap_node_axil` | Top level with AXI4-Lite registers: `rmap_node` + `rmap_axil_regs` + `rmap_pio`. |
| `rmap_node_axil_dma` | `rmap_node_axil` with a DMA for the initiator's data: `rmap_dma_adapt` + axidmaZero Lite. |
| `rmap_dma_adapt` | Keeps the DMA and the initiator in step at packet boundaries, also after an abort. |
| `rmap_axil_regs` | AXI4-Lite control/status register block (256-byte map). |
| `rmap_pio` | 32-bit register PIO FIFOs to/from the initiator's byte streams. |
| `rmap_sync_fifo` | Single-clock first-word-fall-through FIFO (vendor substitution point). |
| `rmap_node` | Initiator + target sharing one SpaceWire link (stream interfaces). |
| `rmap_target` | RMAP target with an AXI4-Lite master (`rmap_axil_master`) or, with `MEM_BURST` > 1, an AXI4 burst master (`rmap_burst_master`). |
| `rmap_initiator` | RMAP initiator. |
| `rmap_rx_demux` | Routes received packets by protocol ID and packet type. |
| `rmap_tx_arb` | Merges transmit packets, round robin, never interleaving packets. |
| `rmap_axil_master` | Single-outstanding 32-bit AXI4-Lite master. |
| `rmap_burst_master` | 32-bit AXI4 master with a word FIFO, for the target's bursts. |
| `rmap_crc8` | RMAP CRC-8 byte update (combinational). |

The SpaceWire side of every block uses the SpaceWire Reloaded N-Char stream: one character per beat, with the end of packet marked by an extra `tlast` beat whose `tdata`/`tuser[0]` is `0` for EOP and `1` for EEP. The full behaviour is specified in [docs/rmap_spec.md](rmap_spec.md).

## Repository layout

| Path | Contents |
| --- | --- |
| `rtl/` | The RMAP RTL (Verilog-2001). Self-contained but for `rmap_node_axil_dma.v`, which uses axidmaZero. |
| `tb/` | Integration testbench (two RMAP nodes over two SpaceWire Reloaded links) and the OpenRMAP interoperability testbench. |
| `tests/` | cocotb regression, Python RMAP reference model, bus models, driver co-simulation port and shim, pytest runner, coverage waivers; `tests/interop/` holds the gen740 interoperability corpus and its generator, and the OpenRMAP netlist builder. |
| `sw/` | C driver (`rmap_node.h`, `rmap_node.c`), its DMA companion (`rmap_dma.h`, `rmap_dma.c`), generated register header (`rmap_node_regs.h`) and its source, the register description `regmap.py`. |
| `docs/` | User guide, core specification, verification, FPGA results, ECSS-E-ST-50-52C compliance matrix, comparison with other RMAP implementations, and the README's block diagram (`architecture.svg`). |
| `fpga/arty_a7/` | Arty A7-100T board system: two nodes linked inside the FPGA, VexRiscv self-test firmware, JTAG host access, hardware test ([README](../fpga/arty_a7/README.md)). |
| `fpga/polarfire_disco/` | The same board system built with Libero SoC for the Microchip PolarFire SoC Discovery Kit ([README](../fpga/polarfire_disco/README.md)). |
| `third_party/axidmaZero/` | axidmaZero (git submodule, pinned at `a00fd92`): the DMA core and its driver, used by `rmap_node_axil_dma`. Its headers are generated into `build/axidma`. |
| `third_party/spacewire_reloaded/` | SpaceWire Reloaded link core (git submodule, used by `tb/` and `fpga/`). |
| `third_party/fcapz/` | fpgacapZero (git submodule, pinned at v0.5.2): the EJTAG-AXI bridge, the VexRiscv CPU and the host package used by `fpga/`. |
| `third_party/gen740_spw_rmap/` | gen740/spw_rmap (git submodule, pinned at v1.0.0): an independent RMAP packet library, used only to generate the interoperability corpus. |
| `third_party/openrmap/`, `third_party/open_logic_ft/` | OpenRMAP (pinned at v1.0.0) and the Open Logic ft commit it pins (git submodules): an independent RMAP target and initiator in VHDL, used only by the `openrmap` bench. |
| `build.py` | Lint, test, register header, interoperability corpus, Vivado and board (firmware, bitstream, programming, hardware test) entry point. |
| `.github/workflows/ci.yml` | GitHub Actions: lint, then the regression and code coverage in parallel parts. `.github/actions/verilator/` builds and caches Verilator. |

## Tools and commands

Requirements: Python 3.11+, [Icarus Verilog](https://github.com/steveicarus/iverilog) 12, [Verilator](https://www.veripool.org/verilator/) 5 (lint, which `test` and `vivado` run first; `--no-lint` skips it; 5.046 or later for `coverage`), [ruff](https://docs.astral.sh/ruff/) (Python lint), a C compiler (`$CC`, else `gcc`; see below), [GHDL](https://github.com/ghdl/ghdl) 4.1 or later (`$GHDL`, else on `PATH`; synthesises OpenRMAP for the `openrmap` bench), a RISC-V gcc for the board firmware (`$RISCV_PREFIX`, a `riscv64-unknown-elf-` style toolchain on `PATH`, or WSL's on Windows) and, for the FPGA numbers and the board, Vivado (Libero SoC with a Synplify Pro licence for the PolarFire build). Regenerating the interoperability corpus (not needed to run the tests) takes a C++23 g++ (`$CXX`, or WSL's on Windows). Tools are looked up on `PATH`; `build.py` reports any that are missing. On Windows, tools not on the Windows `PATH` (typically Verilator) are run through WSL automatically and `build.py` says so; `--runner local` or `--runner wsl` forces one or the other.

The driver co-simulation loads the C driver into the Python that runs cocotb, so the compiler must build native shared libraries for that Python: on Linux the system gcc; on Windows a 64-bit MinGW-w64 gcc, for example the one in a Vitis installation (`<Vitis install>/tps/mingw/10.0.0/win64.o/nt/bin/gcc.exe`): put it on `PATH` or set `CC` to it.

```sh
git clone --recurse-submodules <repository-url> rmapZero
cd rmapZero
# or, in an existing clone:
git submodule update --init

python -m pip install -r requirements-dev.txt   # cocotb, pytest, cocotbext-axi

python build.py lint            # Icarus -Wall + Verilator --lint-only -Wall + C driver -Werror + ruff
python build.py test            # lint, then the full cocotb regression
python build.py test -k target  # one bench: model, regmap, crc8, target, initiator, node, interop, openrmap, node_axil, driver, dma, spw_pair
python build.py coverage        # the regression under Verilator with code coverage of rtl/ (WSL on Windows)
python build.py regs            # regenerate sw/rmap_node_regs.h after editing sw/regmap.py
python build.py dma-headers     # axidmaZero's generated headers -> build/axidma (needed to use rmap_node_axil_dma)
python build.py vivado          # lint, then out-of-context Vivado implementation report
python build.py interop         # regenerate tests/interop/gen740_corpus.json (C++23 g++, WSL on Windows)
python build.py vivado --top rmap_node_axil --param PIO_ENABLE=0
python build.py vivado --top rmap_node_axil_dma
python build.py vivado --dry-run
python build.py polarfire       # PolarFire SoC Discovery Kit build (Libero SoC)
```

Only the top level of the submodules is needed (`--recurse-submodules` also fetches SpaceWire Reloaded's own submodules, which are harmless but unused). Build products go to `sim_build/`, `build/` and `vivado/`, which are not tracked.

## Using the cores

### Target

```verilog
rmap_target #(.ADDR_WIDTH(32), .VERIFY_BYTES(8)) u_tgt (
    .clk(clk), .rst(rst),
    .cfg_tla(8'hFE), .cfg_key(8'h20),
    // commands in / replies out: N-Char streams from/to the link core
    .s_axis_tdata(...), .s_axis_tvalid(...), .s_axis_tready(...), .s_axis_tlast(...), .s_axis_tuser(...),
    .m_axis_tdata(...), .m_axis_tvalid(...), .m_axis_tready(...), .m_axis_tlast(...), .m_axis_tuser(...),
    // accept every well-formed command
    .auth_req(auth_req), .auth_ack(auth_req), .auth_ok(1'b1),
    .auth_tla(), .auth_instr(), .auth_key(), .auth_ila(), .auth_tid(),
    .auth_ext_addr(), .auth_addr(), .auth_len(),
    .stat_done(), .stat_status(), .stat_drop(), .stat_drop_cause(),
    .m_axi_awaddr(...), /* ... AXI4-Lite master ... */ .m_axi_rready(...)
    /* AXI4 bursts: set MEM_BURST and connect m_axi_awlen, awsize, awburst, wlast, arlen, arsize, arburst */
);
```

### Initiator

Present a command descriptor on `cmd_*` with `cmd_valid`; for write and RMW codes, supply exactly `cmd_len` bytes on `s_wr`. Each command produces one response on `rsp_*` (`rsp_status` = RMAP status from the target, `rsp_err` = initiator-detected timeout/CRC/truncation/length errors) and, for reads and RMW, `rsp_len` bytes on `m_rd`. The data is streamed before its CRC is checked: discard it when `rsp_err[3:1]` is not zero. Commands without the reply bit complete when their EOP has been sent. See [docs/rmap_spec.md](rmap_spec.md#initiator-rmap_initiator) for the descriptor fields and the error bits.

### AXI-Lite node

`rmap_node_axil` is the usual top level for a processor-controlled system. Configure the target (TGT_CFG, CONTROL.TGT_ENABLE) and the reply timeout. Then, for each command:

1. Write the descriptor registers.
2. Push write data to TXDATA.
3. Write ACTION.START.
4. While STATUS.BUSY is set, keep pushing write data and draining RXDATA.
5. Read RSP_* when DONE is set (IRQ_STATUS[0], or `irq`), then clear DONE.

Register 0 reads `"RMAP"` (0x524D4150) and register 1 the version. The complete register map, the PIO contract, abort semantics, target authorisation modes and the soft reset are in [docs/rmap_spec.md](rmap_spec.md#axi-lite-node-rmap_node_axil).

### C driver

`sw/rmap_node.c` with `sw/rmap_node.h` and `sw/rmap_node_regs.h` is a bare-metal C99 driver (no allocation, no globals: all state in one `rmap_node_t` per core). It accesses the registers as memory at the base address on a little-endian CPU; TXDATA tails of 1 to 3 bytes use 8- and 16-bit stores, so the interconnect must keep WSTRB for narrow writes. Another access method (a bridge, a big-endian CPU) plugs in through `RMAP_NODE_PORT_HEADER`; see the comment at the top of `rmap_node.h`.

```c
#include "rmap_node.h"

rmap_node_t node;
rmap_rsp_t rsp;
uint8_t buf[256];
static const uint8_t path[] = {3, 7};          /* SpaceWire path to the target */

if (rmap_node_init(&node, RMAP_BASEADDR) != RMAP_NODE_OK)
    return;                                     /* not an rmap_node_axil */
rmap_node_target_config(&node, 0xFE, 0x00, 0, 100000);   /* our TLA, key, accept all */
rmap_node_set_timeout(&node, 100000);           /* reply timeout, clock cycles */
rmap_node_set_enables(&node, 1, 1, 0);          /* initiator, target */

rmap_cmd_t rd = { .code = RMAP_CODE_READ_INC, .tla = 0x42, .key = 0x20, .ila = 0xFE,
                  .tid = 1, .addr = 0x1000, .len = sizeof buf,
                  .path = path, .path_len = sizeof path };
int rc = rmap_node_transact(&node, &rd, NULL, 0, buf, sizeof buf, &rsp, 0);
if (rc == RMAP_NODE_OK && rsp.status == RMAP_STATUS_OK && rsp.err == 0 && !rsp.aborted) {
    /* buf holds rsp.len bytes */
}
```

`rmap_node_transact()` blocks; `rmap_node_start()` and `rmap_node_poll()` do the same work without blocking, for a main loop or an interrupt handler (enable `IRQ_DONE`, `IRQ_RX_AVAIL` and `IRQ_TX_SPACE`). Use a fresh TID per command. Every register, field and constant is in `rmap_node_regs.h` (`RMAP_NODE_<REG>`, `RMAP_NODE_<REG>_<FIELD>_MASK` / `_SHIFT`, `RMAP_CODE_*`, `RMAP_STATUS_*`, `RMAP_RSP_ERR_*`), generated from `sw/regmap.py` by `python build.py regs`; lint and the regression fail if it is stale.

### With SpaceWire Reloaded

Connect `spw_axi_top`'s `m_axis` (received N-Chars) to the node's `s_axis`, and the node's `m_axis` to `spw_axi_top`'s `s_axis`. Bring the link up through `spw_axi_top`'s AXI-Lite registers as usual. [tb/rmap_spw_pair_tb.v](../tb/rmap_spw_pair_tb.v) is a complete two-node example with `rmap_node_axil`.
