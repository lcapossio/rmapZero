# Open RMAP implementations

Author: Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com - 2026

What each project's code and documents say, read in December 2026; the list may not be complete. The FPGA cores were also built and simulated for [Size and speed](#size-and-speed); the software libraries were not run. "Not stated" means that the project's repository says nothing about it.

## FPGA cores

| | Initiator | Target | Read-modify-write | Target memory bus | Language | License | Tested on hardware | Flight heritage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ➤ **rmapZero** | **yes** | **yes** | **yes** | **AXI4-Lite or AXI4 bursts, 32 bits** | **Verilog** | **Apache-2.0** | **yes, both nodes in one FPGA** | **no** |
| [OpenRMAP](https://github.com/open-space-hdl/openrmap) 1.0.0 | yes | yes | yes | AXI4 bursts, 8 to 1024 bits | VHDL | PSI HDL Library License (LGPL with an exception) | target only | no |
| [Shimafuji RMAP Target](https://github.com/shimafujigit/SpaceWireRMAPTargetIP) 1.22 | no | yes | yes | own bus, 8 to 32 bits | VHDL | MIT | not stated | not stated |
| [Caduceus](https://github.com/xVect0r/caduceus) | no | yes | no | byte-wide port | Verilog | MIT | no | no |
| [viniciuskant/spacewire](https://github.com/viniciuskant/spacewire) | no | router registers only | yes | internal registers | SystemVerilog | MIT | not stated | not stated |

- **rmapZero** also has an optional AXI4 DMA for the initiator's data and a C driver. It has not been tested against external SpaceWire equipment.
- **OpenRMAP** protects its buffers with ECC. Its target was tested in the laboratory with commands from a commercial SpaceFibre interface; its initiator is verified by simulation. The `openrmap` test bench of this repository uses version 1.0.0.
- **Shimafuji RMAP Target** (2014) includes its SpaceWire link and uses vendor FIFO and ROM blocks for Xilinx and Altera. Boards by Shimafuji that use SpaceWire and RMAP flew on the [FOXSI-4 sounding rocket](https://arxiv.org/pdf/2601.02788); the paper does not say which RMAP core they contain.
- **Caduceus** answers a read-modify-write command with an error status, and accepts verified writes of up to 4 bytes.
- **viniciuskant/spacewire** is a SpaceWire router; its RMAP target gives access to the router's own registers.

## Size and speed

Measured in December 2026, with every core built and simulated the same way. The tables list the fastest first: by data rate with 1-clock memory, then by Fmax.

| Target | LUTs | FFs | BRAM | Fmax | Write / read, 1-clock memory | Write / read, 10-clock memory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ➤ **rmapZero, 16-word bursts** | **1,049** | **839** | **0** | **~139 MHz** | **100 / 100 MB/s** | **100 / 100 MB/s** |
| OpenRMAP | 3,006 | 4,585 | 1.5 | ~122 MHz | 100 / 100 MB/s | 100 / 100 MB/s |
| ➤ **rmapZero** | **739** | **745** | **0** | **~159 MHz** | **50 / 44 MB/s** | **24 / 22 MB/s** |
| Caduceus | 481 | 348 | 0 | ~126 MHz | 33 / 25 MB/s | 8 / 8 MB/s |
| Shimafuji RMAP Target | 891 | 991 | 1.5 | ~186 MHz | 17 / 14 MB/s | 17 / 14 MB/s |
| viniciuskant/spacewire | 535 | 451 | 0 | ~151 MHz | not measured | not measured |

OpenRMAP's target was built together with its registers, with the initiator and the user-packet port switched off (`Initiator_g`, `Passthrough_g` = false): 4,227 LUTs and 5,705 FFs in total; the table gives the target's share, and Fmax is that of the whole build. viniciuskant/spacewire reaches only its router's registers, so it has no memory transfer to measure.

| Initiator, target and registers | LUTs | FFs | BRAM | Fmax |
| --- | ---: | ---: | ---: | ---: |
| ➤ **rmapZero (`rmap_node_axil`)** | **2,278** | **2,187** | **0** | **~142 MHz** |
| ➤ **rmapZero, 16-word bursts** | **2,599** | **2,281** | **0** | **~138 MHz** |
| OpenRMAP | 5,634 | 6,612 | 1.5 | ~112 MHz |

**Versions:** rmapZero 1.2.0 with target bursts (`7dbda2a`), OpenRMAP 1.0.0, Shimafuji RMAP Target 1.22 (`e6ba863`), Caduceus `4043f7b`, viniciuskant/spacewire `37822e0`.

**Builds:** Vivado 2025.2, Artix-7 `xc7a100tcsg324-1` (-1 speed grade), each core alone (out of context), placed and routed, with its default parameters (32-bit memory bus where configurable; OpenRMAP bursts of up to 16 words) except `MEM_BURST` = 16 where stated. LUTs, FFs and BRAM (in 36 Kbit blocks) are from a build with a 100 MHz clock constraint. Fmax is 1 / (5 ns - worst setup slack) of a second build with a 200 MHz constraint, which no core met; [FPGA results](fpga_results.md) gives lower values because its builds aim for 100 MHz.

**Data rates:** simulated in Vivado's simulator, with incrementing writes without verify and incrementing reads of 256 and 1,024 bytes, and the packet streams never stalled. The rate comes from the extra clocks that the longer transfer takes, so it leaves out the fixed cost of each command. It is given for a 100 MHz clock. "1-clock" and "10-clock" is the time the memory takes to answer an access. A 400 Mbit/s SpaceWire link carries at most 40 MB/s of data.

**Limits:**

- The cores differ in features. OpenRMAP's size includes ECC, a 256-byte verify buffer (rmapZero: 8 bytes) and, in the full core, an initiator with up to 8 commands in flight (rmapZero: one).
- Shimafuji RMAP Target was built without its SpaceWire link, with equivalents in place of its Xilinx FIFO and ROM blocks.
- The data rates of the initiators were not measured.
- These are results for one FPGA family and one tool version.

## Software libraries

| | Language | Sends commands | Answers commands | Read-modify-write | License |
| --- | --- | --- | --- | --- | --- |
| [SpaceWireRMAPLibrary](https://github.com/yuasatakayuki/SpaceWireRMAPLibrary) | C++ | yes | yes | none found | MIT |
| [spacewire-rmap](https://github.com/ienorand/spacewire-rmap) | C | yes | yes | yes | BSD-2-Clause |
| [gen740/spw_rmap](https://github.com/gen740/spw_rmap) | C++, Python | yes | yes | no | MIT |
| [PySpW](https://github.com/robios/PySpW) | Python | yes | no | no | MIT |
| [SpaceWire++](https://github.com/SocExplorer/SpaceWirePP) | C++ | builds the packets | no | no | GPL-2.0-or-later |

SpaceWireRMAPLibrary flew on FOXSI-4, according to the same paper.
