# Open RMAP implementations

Author: Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com - 2026

What each project's code and documents say, read in December 2026. The projects were not run for this comparison, and the list may not be complete. "Not stated" means that the project's repository says nothing about it.

## FPGA cores

| | Initiator | Target | Read-modify-write | Target memory bus | Language | License | Tested on hardware | Flight heritage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **rmapZero** | yes | yes | yes | AXI4-Lite or AXI4 bursts, 32 bits | Verilog | Apache-2.0 | yes, both nodes in one FPGA | no |
| [OpenRMAP](https://github.com/open-space-hdl/openrmap) 1.0.0 | yes | yes | yes | AXI4 bursts, 8 to 1024 bits | VHDL | PSI HDL Library License (LGPL with an exception) | target only | no |
| [Shimafuji RMAP Target](https://github.com/shimafujigit/SpaceWireRMAPTargetIP) 1.22 | no | yes | yes | own bus, 8 to 32 bits | VHDL | MIT | not stated | not stated |
| [Caduceus](https://github.com/xVect0r/caduceus) | no | yes | no | byte-wide port | Verilog | MIT | no | no |
| [viniciuskant/spacewire](https://github.com/viniciuskant/spacewire) | no | router registers only | yes | internal registers | SystemVerilog | MIT | not stated | not stated |

- **rmapZero** also has an optional AXI4 DMA for the initiator's data and a C driver. It has not been tested against external SpaceWire equipment.
- **OpenRMAP** protects its buffers with ECC. Its target was tested in the laboratory with commands from a commercial SpaceFibre interface; its initiator is verified by simulation. The `openrmap` test bench of this repository uses version 1.0.0.
- **Shimafuji RMAP Target** (2014) includes its SpaceWire link and uses vendor FIFO and ROM blocks for Xilinx and Altera. Boards by Shimafuji that use SpaceWire and RMAP flew on the [FOXSI-4 sounding rocket](https://arxiv.org/pdf/2601.02788); the paper does not say which RMAP core they contain.
- **Caduceus** answers a read-modify-write command with an error status, and accepts verified writes of up to 4 bytes.
- **viniciuskant/spacewire** is a SpaceWire router; its RMAP target gives access to the router's own registers.

## Software libraries

| | Language | Sends commands | Answers commands | Read-modify-write | License |
| --- | --- | --- | --- | --- | --- |
| [SpaceWireRMAPLibrary](https://github.com/yuasatakayuki/SpaceWireRMAPLibrary) | C++ | yes | yes | none found | MIT |
| [spacewire-rmap](https://github.com/ienorand/spacewire-rmap) | C | yes | yes | yes | BSD-2-Clause |
| [gen740/spw_rmap](https://github.com/gen740/spw_rmap) | C++, Python | yes | yes | no | MIT |
| [PySpW](https://github.com/robios/PySpW) | Python | yes | no | no | MIT |
| [SpaceWire++](https://github.com/SocExplorer/SpaceWirePP) | C++ | builds the packets | no | no | GPL-2.0-or-later |

SpaceWireRMAPLibrary flew on FOXSI-4, according to the same paper.
