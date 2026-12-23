# Arty A7 board system

Author: Leonardo Capossio - bard0 design - hello@bard0.com, 2026

Hardware bring-up of the RMAP node on a Digilent Arty A7-100T: two
RMAP nodes with `spw_axi_top` links (A and B) whose SpaceWire data/strobe pairs
are cross-connected inside the FPGA, a VexRiscv running a self-test with the C
drivers, and the fcapz EJTAG-AXI bridge so the host can drive the same bus
over JTAG.

```
            JTAG (USER4)                               USB-UART 115200 8N1
                |                                              ^
   fcapz EJTAG-AXI bridge                                      |
     -> AXI4 burst splitter -s0                                |
   VexRiscv (fw/main.c) -----s1    rmap_board_xbar    m1--- memory A (16 KB)
   node A RMAP target -------s2  (axiZero, AXI4-Lite, m2--- memory B (16 KB)
   node B target -> splitter-s3   register slices)    m0--- rmap_board_regbus
   node A DMA -> splitter ---s4                              |- system registers
                                                             |- node A RMAP registers
   node A  <== D/S ==>  node B                               |- node A SpaceWire CSR
   (10 Mbit/s, internal)                                     |- node B RMAP registers
                                                             |- node B SpaceWire CSR
                                                             `- node A DMA registers
```

Node A is an `rmap_node_axil_dma`: its initiator's data moves by DMA between
memory A and the link. Node B is an `rmap_node_axil` with PIO, so the
two can be compared. Node B's target uses 16-word AXI4 bursts (`MEM_BURST`),
node A's single AXI4-Lite accesses.

Everything runs on the 100 MHz board clock. `rtl/rmap_board_sys.v` is the
vendor-neutral system (simulated in the regression); `rtl/arty_a7_rmap_top.v`
adds the Xilinx-specific parts: the BSCANE2-based bridge, reset synchroniser
and pins. The bridge, the DMA and node B's target issue AXI4 bursts; `rtl/rmap_board_axi2lite.v` splits
them into single AXI4-Lite beats in front of the crossbar, whose own AXI4 to
AXI4-Lite adapter forwards only the first beat of a burst.

## Address map

| Base          | Size  | Slave                                                 |
|---------------|-------|-------------------------------------------------------|
| `0x4000_0000` | 4 KB  | system registers (`rtl/rmap_board_regs.v`)            |
| `0x4001_0000` | 4 KB  | node A `rmap_node_axil_dma` registers (`docs/`)       |
| `0x4001_1000` | 4 KB  | node A `spw_axi_top` CSR                              |
| `0x4002_0000` | 4 KB  | node B `rmap_node_axil` registers                     |
| `0x4002_1000` | 4 KB  | node B `spw_axi_top` CSR                              |
| `0x4003_0000` | 64 KB | node A DMA registers (axidmaZero Lite)                |
| `0x4004_0000` | 16 KB | memory A                                              |
| `0x4005_0000` | 16 KB | memory B                                              |

Other addresses answer DECERR. The DMA reaches memory A only and gets DECERR
everywhere else. The RMAP targets are bus masters on the same
map, so an RMAP command to node A (logical address 0x10, key 0x0A) or node B
(0x20, 0x0B) reaches any slave, the memories in particular. The VexRiscv runs
from its private 64 KB RAM at `0x0` and has a cycle counter at `0x1000_0000`.
`board_map.py` is the single description of the map, the system registers and
the firmware protocol; it generates `fw/board_map.h`.

### System registers

| Offset | Name      | Access | Description                                          |
|--------|-----------|--------|------------------------------------------------------|
| 0x00   | ID        | RO     | ASCII `RMBS` (0x524D4253)                            |
| 0x04   | VERSION   | RO     | {major[31:16], minor[15:8], patch[7:0]} = 1.1.0      |
| 0x08   | SCRATCH   | RW     | scratch                                              |
| 0x0C   | LED       | RW     | [3:0] LD4-LD7                                        |
| 0x10   | FW_CMD    | RW     | host to firmware: 1 = run the self-test (firmware clears it) |
| 0x14   | FW_STATUS | RW     | firmware: {runs[31:16], step[15:8], state[7:0]}; state 1 running, 2 pass, 3 fail |
| 0x18   | FW_DETAIL | RW     | firmware: failing value on a failure                 |
| 0x1C   | UART      | W / R  | write [7:0] sends a byte (dropped while busy); read [0] busy |
| 0x20   | CLOCK_HZ  | RO     | 100000000                                            |
| 0x24   | INPUTS    | RO     | [3:0] BTN0-BTN3                                      |

## Firmware

`fw/main.c` (RV32I, bare metal, built with `sw/rmap_node.c`,
`sw/rmap_dma.c`, the axidmaZero Lite driver and the fcapz VexRiscv boot code) configures both nodes, brings both links up, then has
each node run commands against the other: a 23-byte write at an odd address,
read back, a verified write, a 64-byte read, a read-modify-write, a command
with a wrong key (must answer INVALID_KEY and change nothing), and a read of
the system ID through the target. Reply data is checked against the target
memory and the memory against the bus. Then both links are set to 100 Mbit/s
and a 2 KB write and a 2 KB read are timed from node A (DMA) and from node B
(PIO); the clock counts go to the console and to the report at `0x4004_3F00`.
That rate is one bit per clock, which the generic receiver can only follow
because both ends of the link share the clock inside the FPGA. The console shows the steps and
`PASS`; LEDs show 0b0111 on a pass (LD4/LD5: links up, LD6: pass) and LD7 on
a failure. After a run the firmware only watches `FW_CMD`, so the host can
use the nodes.

## Build and run

Needs Vivado (2025.2 used) and a RISC-V gcc (`$RISCV_PREFIX`, a known prefix
on PATH, or on Windows WSL's `riscv64-unknown-elf-gcc`).

```
python build.py board           # lint, firmware, bitstream -> vivado/arty_a7/
python build.py board-program   # program the Arty through hw_server
python build.py board-test      # hardware test over JTAG
```

`board-program` opens the one hw_server target matching
`*/xilinx_tcf/Digilent/*`; with other Digilent cables connected, set
`RMAP_HW_TARGET` to the full target name (e.g.
`localhost:3121/xilinx_tcf/Digilent/<serial>`). `board-test`
(`test_board_hw.py`) uses the fcapz host package from `third_party/fcapz`
with the device named `xc7a100t`; it checks the registers, bursts and
decode errors, has the firmware run its self-test, and then drives both nodes
from the PC with the C drivers, loaded through `tests/cosim_shim.c` and
`tests/cosim_dma_shim.c` with their register accesses going over JTAG.

### Results

Vivado 2025.2, xc7a100tcsg324-1, whole design (bridge, VexRiscv, crossbars,
two nodes, one with DMA, memories): 10,803 LUT, 10,461 FF, 27 BRAM tiles, WNS
+0.216 ns at 100 MHz. On the board (2026-12-23, core 1.2.0, fcapz v0.5.2) all six hardware tests pass; the
firmware reports its self-test result in a register the test reads, and prints
its steps, the clock counts below and `PASS` on the UART console.

DMA against PIO, measured on the board: one 2,048-byte RMAP command (writes
with reply) to the other node's memory, 100 Mbit/s link, 100 MHz clock,
VexRiscv running the C drivers, timed from the driver call to its return. The
link carries at most 10 MB/s of data at this rate, so node B's target bursts do
not change these figures.

| Transfer | DMA (node A)             | PIO (node B)             | DMA is |
|----------|--------------------------|--------------------------|--------|
| write    | 27,657 clocks, 7.40 MB/s | 77,738 clocks, 2.63 MB/s | 2.8x   |
| read     | 23,994 clocks, 8.54 MB/s | 91,795 clocks, 2.23 MB/s | 3.8x   |

The board simulation (`tests/cocotb_rmap_board.py`, part of
`python build.py test`) runs the same firmware on `rmap_board_sys`, with
cocotb on the debug port in the bridge's place.

## Crossbars

`rtl/rmap_board_xbar.v` (masters, memories, register window) and
`rtl/rmap_board_regbus.v` (the registers) are generated by the axiZero crossbar
generator from `rmap_board_xbar.yaml` and committed. One crossbar with all
eight slaves misses 100 MHz with five masters. After changing the YAML, regenerate it
with `AXIZERO_DIR=<axiZero checkout> python build.py xbar` (needs Java and sbt,
or WSL with them); lint fails while the RTL does not match the YAML.
