# FPGA resource usage and timing

Author: Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com - 2026

Each configuration was synthesised and implemented **out of context** with Vivado 2025.2 for the Digilent Arty A7-100T part `xc7a100tcsg324-1` (Artix-7, -1 speed grade). The single clock was constrained at 100 MHz. Common parameters: `ADDR_WIDTH` = 32, `VERIFY_BYTES` = 8, `MAX_PATH` = 8, and for `rmap_node_axil`, `PIO_DEPTH_LOG2` = 6 (64-entry FIFOs). Fmax is derived from the post-route worst setup slack: Fmax = 1 / (10 ns − WNS). Reproduce with `python build.py vivado [--top rmap_node_axil] [--param PIO_ENABLE=0]`.

| Configuration | LUTs | of which LUTRAM | FFs | BRAM | DSP | WNS @ 100 MHz | Fmax |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `rmap_node` (stream interfaces) | 1,348 | 0 | 1,331 | 0 | 0 | +2.040 ns | ~126 MHz |
| `rmap_node`, `MEM_BURST` = 16 | 1,644 | 24 | 1,425 | 0 | 0 | +2.223 ns | ~129 MHz |
| `rmap_node_axil`, PIO FIFOs (default) | 2,278 | 96 | 2,187 | 0 | 0 | +1.378 ns | ~116 MHz |
| `rmap_node_axil`, `MEM_BURST` = 16 | 2,599 | 120 | 2,281 | 0 | 0 | +1.125 ns | ~113 MHz |
| `rmap_node_axil`, `PIO_ENABLE` = 0 (external streams) | 1,907 | 0 | 2,036 | 0 | 0 | +1.772 ns | ~122 MHz |
| `rmap_node_axil_dma` (axidmaZero Lite, default parameters) | 3,031 | 52 | 3,095 | 1 | 0 | +1.262 ns | ~114 MHz |

Breakdown of the default `rmap_node_axil`:

| Instance | LUTs | FFs |
| --- | ---: | ---: |
| `rmap_node` | 1,324 | 1,331 |
| — `rmap_target` (incl. `rmap_axil_master`: 17 LUTs, 137 FFs) | 709 | 745 |
| — `rmap_initiator` | 495 | 543 |
| — `rmap_rx_demux` | 86 | 39 |
| `rmap_axil_regs` | 710 | 757 |
| `rmap_pio` (two 64 × 36-bit FIFOs in distributed RAM: 96 LUTRAMs) | 264 | 99 |

With `MEM_BURST` = 16 the target takes 1,024 LUTs and 839 FFs, of which `rmap_burst_master` 389 LUTs (24 of them LUTRAM, for its 32-word FIFO) and 229 FFs.

In `rmap_node_axil_dma` the DMA (`axidmaz_lite_core`) takes 1,085 LUTs, 1,045 FFs and the block RAM; the node around it takes 1,931 LUTs and 2,035 FFs.

`rmap_tx_arb` does not appear as a separate instance in Vivado's hierarchical report: its logic is optimised into the surrounding hierarchy. As a result the instance rows do not add up exactly to the totals.

The worst paths are:

- `rmap_node`: from the target's byte counter to its state register (13 levels, 7 of them carry).
- `rmap_node_axil` with PIO, with and without bursts: from the register block's command code to the reset of a command counter (10 levels, 4 of them carry).
- External-stream build: from the initiator's receive state register to its reply TID enables (6 levels).
- `rmap_node_axil_dma`: from the DMA's receive channel state to the initiator's receive state register (7 levels).

No DSP is used, and block RAM only by the DMA. Most of the flip-flops are registers: the verify/RMW buffer (8 bytes), the 12-byte reply address, the initiator's latched command descriptor (including the 8-byte path and 12-byte reply address) and the register block's descriptor copy, counters and response mailbox. The PIO FIFOs map to distributed RAM. For deeper FIFOs, `rmap_sync_fifo` is the place to substitute a block-RAM FIFO.

A 100 MHz node is more than enough for SpaceWire, whose link rates are at most a few hundred Mbit/s, i.e. a few tens of MB/s:

- The target needs one cycle per character, plus one AXI4-Lite access per 32-bit word when `MEM_BURST` = 1 ([measured rates](rmap_spec.md#memory-bursts)).
- The initiator sends one character per cycle.

These are out-of-context numbers, with no I/O and no SpaceWire core; add the SpaceWire Reloaded core's own figures for a complete link.
