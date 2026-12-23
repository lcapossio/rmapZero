# rmapZero

Author: Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com - 2026

rmapZero reads and writes memory in another device over a SpaceWire link. It implements the **Remote Memory Access Protocol** (RMAP, ECSS-E-ST-50-52C) in plain Verilog-2001, for any FPGA or ASIC.

It has two halves, usable separately or together as one node:

- The **initiator** sends read, write and read-modify-write commands and returns the replies.
- The **target** executes the commands it receives on an AXI4-Lite bus, or with AXI4 bursts for speed (`MEM_BURST`).

![Block diagram: a CPU programs the registers and the DMA over AXI4-Lite. The DMA moves data between memory and the RMAP initiator. The RMAP target accesses memory by itself. Packet routing connects both to one SpaceWire link.](docs/architecture.svg)

*The node with DMA. Memory arrows point from the block that starts the access; the 8-bit streams carry data in both directions.*

## Index

[Features](#features) · [Choose a top level](#choose-a-top-level) · [Quick start](#quick-start) · [Use it in a design](#use-it-in-a-design) · [Size and speed](#size-and-speed) · [Verification](#verification) · [Other open RMAP cores](#other-open-rmap-cores) · [Documentation](#documentation) · [Author and license](#author-and-license)

## Features

- **All RMAP commands**: read, write and read-modify-write, with verified writes, SpaceWire paths and reply addresses.
- **Full error handling**: every RMAP status code, reply timeout, abort, and a recorded cause for each discarded packet.
- **Access control**: a key, a logical address, and a hook that lets your logic accept or reject each command.
- **Optional DMA**: moves the initiator's data in AXI4 bursts, using [axidmaZero](https://github.com/lcapossio/axidmaZero).
- **C driver**: bare-metal C99, with polling or interrupts.
- **Portable**: one clock, synchronous reset, no vendor primitives.

## Choose a top level

| Module | Use it when |
| --- | --- |
| `rmap_node_axil_dma` | A CPU controls the node and moves a lot of data. |
| `rmap_node_axil` | A CPU controls the node and transfers are small (data goes through registers), or you have your own data mover. |
| `rmap_node` | Your own logic drives it through streams, without a CPU. |
| `rmap_target`, `rmap_initiator` | You need only one half. |

The SpaceWire side is an 8-bit AXI-Stream in each direction. It connects directly to [SpaceWire Reloaded](https://github.com/lcapossio/spacewire_reloaded); any other link core needs the same [stream format](docs/rmap_spec.md#stream-interface).

## Quick start

You need Python 3.11+, Icarus Verilog 12, Verilator 5, ruff, GHDL 4.1+, a C compiler and a RISC-V gcc. [Tools and commands](docs/user_guide.md#tools-and-commands) has the details, including Windows.

```sh
git clone --recurse-submodules <repository-url> rmapZero
cd rmapZero
python -m pip install -r requirements-dev.txt

python build.py lint            # check the RTL, the C driver and the scripts
python build.py test            # lint, then every simulation
python build.py test -k target  # one test bench
```

With Vivado, `python build.py vivado` reports size and timing. To try it on hardware, use the [Arty A7-100T design](fpga/arty_a7/README.md): two nodes on one FPGA, with a self-test and a test from the PC over JTAG.

## Use it in a design

1. Add `rtl/` to your project. For the DMA version, also add axidmaZero and run `python build.py dma-headers`.
2. Connect the streams to your SpaceWire core, and the AXI ports to your bus.
3. Add `sw/rmap_node.c` to your firmware (and `sw/rmap_dma.c` for DMA).

Reading 256 bytes from a remote device:

```c
rmap_node_t node;
rmap_rsp_t rsp;
uint8_t buf[256];

if (rmap_node_init(&node, RMAP_BASEADDR) != RMAP_NODE_OK)
    return;                              /* no core at this address */
rmap_node_set_timeout(&node, 100000);    /* reply timeout, clock cycles */
rmap_node_set_enables(&node, 1, 0, 0);   /* initiator on, target off */

rmap_cmd_t rd = { .code = RMAP_CODE_READ_INC, .tla = 0x42, .key = 0x20,
                  .ila = 0xFE, .tid = 1, .addr = 0x1000, .len = sizeof buf };
int rc = rmap_node_transact(&node, &rd, NULL, 0, buf, sizeof buf, &rsp, 0);
if (rc == RMAP_NODE_OK && rsp.status == RMAP_STATUS_OK && rsp.err == 0 && !rsp.aborted) {
    /* buf holds rsp.len bytes */
}
```

The [user guide](docs/user_guide.md#using-the-cores) covers the target, the RTL ports and running without a CPU.

## Size and speed

Each core alone (out of context), Vivado 2025.2, Artix-7 `xc7a100tcsg324-1`, 100 MHz clock constraint, default parameters:

| Top level | LUTs | FFs | BRAM | Fmax |
| --- | ---: | ---: | ---: | ---: |
| `rmap_node` | 1,348 | 1,331 | 0 | ~126 MHz |
| `rmap_node_axil` | 2,278 | 2,187 | 0 | ~116 MHz |
| `rmap_node_axil`, 16-word target bursts | 2,599 | 2,281 | 0 | ~113 MHz |
| `rmap_node_axil_dma` | 3,031 | 3,095 | 1 | ~114 MHz |

Measured on the Arty A7-100T with 2 KB transfers, a 100 Mbit/s link (at most 10 MB/s of data) and a 100 MHz clock:

| | DMA | Through registers |
| --- | ---: | ---: |
| Write | 7.40 MB/s | 2.63 MB/s |
| Read | 8.54 MB/s | 2.23 MB/s |

[FPGA results](docs/fpga_results.md) has the breakdown and the critical paths.

## Verification

- **Simulation**: cocotb tests against a Python model of the protocol, with random traffic, back-pressure and injected errors.
- **Standard**: reproduces the example packets of the standard's Annex A.4 byte for byte.
- **Interoperability**: tested in simulation against two independent implementations, [gen740/spw_rmap](https://github.com/gen740/spw_rmap) and [OpenRMAP](https://github.com/open-space-hdl/openrmap).
- **Hardware**: tested on the Arty A7, with both nodes in one FPGA. It has not been tested against external SpaceWire equipment.
- **PolarFire SoC**: the [Discovery Kit design](fpga/polarfire_disco/README.md) builds and meets timing, but has not run on a board.

The core is not certified and has no flight heritage. The [compliance matrix](docs/rmap_compliance.md) is a self-assessment against every requirement of the RMAP standard's clause 5.

## Other open RMAP cores

From each project's code and documents, December 2026:

| | Initiator | Target | Read-modify-write | Target memory bus | Language | License | Tested on hardware | Flight heritage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ➤ **rmapZero** | **yes** | **yes** | **yes** | **AXI4-Lite or AXI4 bursts, 32 bits** | **Verilog** | **Apache-2.0** | **yes, both nodes in one FPGA** | **no** |
| [OpenRMAP](https://github.com/open-space-hdl/openrmap) 1.0.0 | yes | yes | yes | AXI4 bursts, 8 to 1024 bits | VHDL | PSI HDL Library License (LGPL with an exception) | target only | no |
| [Shimafuji RMAP Target](https://github.com/shimafujigit/SpaceWireRMAPTargetIP) 1.22 | no | yes | yes | own bus, 8 to 32 bits | VHDL | MIT | not stated | not stated |
| [Caduceus](https://github.com/xVect0r/caduceus) | no | yes | no | byte-wide port | Verilog | MIT | no | no |
| [viniciuskant/spacewire](https://github.com/viniciuskant/spacewire) | no | router registers only | yes | internal registers | SystemVerilog | MIT | not stated | not stated |

rmapZero also has a DMA for the initiator and a C driver. OpenRMAP has error-corrected (ECC) buffers, which rmapZero does not. [The comparison](docs/comparison.md) adds the software libraries.

Size and speed of each core alone, all built here with Vivado 2025.2 for the Artix-7 `xc7a100tcsg324-1`. Data rates are simulated at 100 MHz. Fastest first: by data rate, then by Fmax:

| Target | LUTs | FFs | BRAM | Fmax | Write / read, 1-clock memory | Write / read, 10-clock memory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ➤ **rmapZero, 16-word bursts** | **1,049** | **839** | **0** | **~139 MHz** | **100 / 100 MB/s** | **100 / 100 MB/s** |
| OpenRMAP | 3,006 | 4,585 | 1.5 | ~122 MHz | 100 / 100 MB/s | 100 / 100 MB/s |
| ➤ **rmapZero** | **739** | **745** | **0** | **~159 MHz** | **50 / 44 MB/s** | **24 / 22 MB/s** |
| Caduceus | 481 | 348 | 0 | ~126 MHz | 33 / 25 MB/s | 8 / 8 MB/s |
| Shimafuji RMAP Target | 891 | 991 | 1.5 | ~186 MHz | 17 / 14 MB/s | 17 / 14 MB/s |
| viniciuskant/spacewire | 535 | 451 | 0 | ~151 MHz | not measured | not measured |

| Initiator, target and registers | LUTs | FFs | BRAM | Fmax |
| --- | ---: | ---: | ---: | ---: |
| ➤ **rmapZero (`rmap_node_axil`)** | **2,278** | **2,187** | **0** | **~142 MHz** |
| ➤ **rmapZero, 16-word bursts** | **2,599** | **2,281** | **0** | **~138 MHz** |
| OpenRMAP | 5,634 | 6,612 | 1.5 | ~112 MHz |

Fmax comes from builds that aim for 200 MHz, so it is higher than under [Size and speed](#size-and-speed). The cores differ in features, so size alone does not rank them. [Conditions and limits](docs/comparison.md#size-and-speed).

## Documentation

| Document | Contents |
| --- | --- |
| [User guide](docs/user_guide.md) | Tools, build commands, repository layout, integration, C driver |
| [Core specification](docs/rmap_spec.md) | Exact behaviour, register map, integration notes |
| [Verification](docs/verification.md) | What every test bench checks, code coverage |
| [FPGA results](docs/fpga_results.md) | Resource usage and timing |
| [Compliance matrix](docs/rmap_compliance.md) | Clause-by-clause status against the standard |
| [Comparison](docs/comparison.md) | Other open RMAP cores and software libraries |
| [Arty A7](fpga/arty_a7/README.md), [PolarFire SoC](fpga/polarfire_disco/README.md) | Board designs |

## Author and license

Leonardo Capossio - [bard0 design](https://www.bard0.com) - hello@bard0.com

Apache-2.0, see [LICENSE](LICENSE). The submodules in `third_party/` keep their own licenses, listed in [NOTICE](NOTICE). The RMAP RTL in `rtl/` contains no third-party code; only `rmap_node_axil_dma` needs any, axidmaZero.
