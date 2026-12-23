# PolarFire SoC Discovery Kit build

Author: Leonardo Capossio - bard0 design - hello@bard0.com, 2026

The [Arty A7 board system](../arty_a7/README.md) built for the Microchip
PolarFire SoC Discovery Kit (`MPFS-DISCO-KIT`, `MPFS095T-1FCSG325E`) with
Libero SoC. It has two RMAP nodes with SpaceWire Reloaded `spw_axi_top` links, node A with
DMA (`rmap_node_axil_dma`) and node B with PIO (`rmap_node_axil`), with their data/strobe lines cross-connected inside the FPGA, a
VexRiscv running the same self-test firmware, the board crossbars and two
16 KB memories. Only the fabric is used; the MSS is left out.

Differences from the Arty build:

- The 100 MHz system clock comes from a PF_CCC PLL on the 50 MHz board oscillator
  (`CLOCK_HZ` = 100 MHz, as on the Arty), so the links run at 10 Mbit/s with the
  same firmware. The build script generates the PLL core (`PF_CCC_C0`); the reset
  is held until the PLL is locked.
- The DMA sources are preprocessed into one Verilog-2001 file
  (`build/libero/axidma_flat.v`) with axidmaZero's parameter checks left out:
  Synplify rejects their elaboration-time `$error` in Verilog-2001 mode. Lint,
  simulation and the Vivado builds apply the checks.
- No host debug bridge: its crossbar port is tied idle.
- The console UART is not brought out. The self-test result is shown on the LEDs.
- The reset stretcher counts up from 0, because PolarFire fabric registers power up
  at 0 and Synplify ignores non-zero initial values. `SWITCH1` or a loss of PLL lock
  restarts the system.
- Synplify reads the firmware RAM's `$readmemh` image, and Libero lists the RAM
  as an initialised client stored in sNVM. The build stops before the design
  initialisation data is generated, though (see Results).

| File | Contents |
|---|---|
| `rtl/mpfs_disco_rmap_top.v` | Top: PLL, reset, `rmap_board_sys`, LEDs |
| `rtl/lint/PF_CCC_C0.v` | Stand-in for the generated PLL, so the top elaborates in lint without Libero |
| `mpfs_disco.pdc` | Bank 0 at 1.8 V; oscillator, `SWITCH1` and LED pins |
| `mpfs_disco.sdc` | Board timing exceptions; the clocks come from Libero's derived constraints |
| `pf_board.py` | Source list, PLL configuration, Libero Tcl generation, Libero lookup (used by `build.py`) |

## Build

Needs Libero SoC (2025.2 used), either on `PATH` or set with `LIBERO_DIR`
(the `Libero_SoC` install directory). Synplify Pro must be able to check out
`synplifypro_actel`. With a floating licence, the licence server must be
running and `SNPSLMD_LICENSE_FILE` (or `LM_LICENSE_FILE`) must point at it,
for example `1702@localhost`. The PLL core, PF_CCC 2.2.220, must be in
the Libero vault: download it from the Libero Catalog, or run
`download_core -vlnv {Actel:SgCore:PF_CCC:2.2.220} -location {www.microchip-ip.com/repositories/SgCore}`
in a Libero Tcl script. The firmware needs a RISC-V gcc, as for the Arty build.

```sh
python build.py polarfire        # lint, firmware, then Libero: synthesis, place and route, timing, programming data
```

The project is created from scratch in `build/libero/rmap_mpfs_disco` on
every run. The Verilog mode is set to Verilog-2001 because SpaceWire
Reloaded names signals `do`, which is a SystemVerilog keyword.

LEDs: none lit while the self-test runs; LED1 and LED2 when both links are
running; LED1–LED3 when the test passes; LED4 on a failure.

## Results

MPFS095T-1FCSG325E, Libero SoC 2025.2 (Synplify Pro W-2025.03M-SP1-1),
default settings, 100 MHz system clock, 2026-12-23. Node B's target
uses 16-word AXI4 bursts (`MEM_BURST`), as on the Arty:

| Resource | Used | Available |
|---|---:|---:|
| 4LUT | 19,238 | 93,516 |
| DFF | 10,880 | 93,516 |
| LSRAM (20 Kbit) | 51 | 308 |
| uSRAM (64 × 12) | 32 | 876 |
| PLL | 1 | 8 |
| Global clocks | 1 | 48 |

| Instance | 4LUT | DFF | uSRAM | LSRAM |
|---|---:|---:|---:|---:|
| Node A: `rmap_node_axil_dma` | 6,088 | 3,162 | 7 | 2 |
| — `rmap_node_axil`, external streams | 3,975 | 1,994 | 4 | 0 |
| — axidmaZero Lite | 2,083 | 1,153 | 3 | 2 |
| Node B: `rmap_node_axil`, PIO FIFOs | 5,024 | 2,339 | 13 | 0 |
| — `rmap_node` | 2,943 | 1,413 | 7 | 0 |
| — `rmap_axil_regs` | 1,734 | 756 | 0 | 0 |
| — `rmap_pio` | 343 | 170 | 6 | 0 |
| SpaceWire Reloaded `spw_axi_top` (node B) | 567 | 381 | 2 | 0 |

The 4LUT and DFF counts include the RAM interface logic (12 of each per uSRAM,
36 per LSRAM). The VexRiscv with its 64 KB RAM accounts for 3,776 4LUTs and 33
LSRAMs, and the two crossbars for 2,029 4LUTs. PolarFire logic is built from
4-input LUTs, so the LUT counts are not comparable with the Artix-7 6-input LUT
figures.

Timing (SmartTime, multi-corner, post-layout): met at 100 MHz, with worst setup
slack +4.508 ns and worst hold slack +0.059 ns. The worst setup path is in node B,
from the register block's write strobes to the PIO's transmit byte counter, with a
minimum period of 5.357 ns.

Not yet run on the board. Two things block a board run:

- **Firmware RAM initialisation.** Libero's `generate_design_initialization_data`
  fails: the 64 KB firmware RAM needs 522 sNVM pages and the MPFS095T has 221
  (about 56 KB). The firmware is about 14 KB, so the fix is a smaller RAM, which
  needs a matching link script, or storing the image elsewhere (uPROM or SPI flash).
- **Reset release.** The system controller fills the RAMs after the fabric starts
  running, so the reset has to be held until initialisation is done (`PF_INIT_MONITOR`).
  The current 255-cycle reset stretcher does not wait for it.
