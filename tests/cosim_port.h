/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * rmap_node driver port for the co-simulation and the board hardware test:
 * every register access goes to Python callbacks, with the device base
 * address added, which run them on the simulated AXI bus (or over JTAG) with
 * the matching byte strobes.
 */
#ifndef COSIM_PORT_H
#define COSIM_PORT_H

#include <stdint.h>

typedef uint32_t (*cosim_rd_fn)(uint32_t off);
typedef void (*cosim_wr_fn)(uint32_t off, uint32_t val, uint32_t strb);

extern cosim_rd_fn cosim_rd;
extern cosim_wr_fn cosim_wr;

#define COSIM_ADDR(n, off) ((uint32_t)((n)->base + (off)))
#define COSIM_LANE(off)    (8u * ((uint32_t)(off) & 3u))

#define RMAP_NODE_RD32(n, off)    cosim_rd(COSIM_ADDR(n, off))
#define RMAP_NODE_WR32(n, off, v) cosim_wr(COSIM_ADDR(n, off), (uint32_t)(v), 0xFu)
#define RMAP_NODE_WR16(n, off, v) \
    cosim_wr(COSIM_ADDR(n, off) & ~3u, ((uint32_t)(v) & 0xFFFFu) << COSIM_LANE(off), \
             0x3u << ((uint32_t)(off) & 3u))
#define RMAP_NODE_WR8(n, off, v) \
    cosim_wr(COSIM_ADDR(n, off) & ~3u, ((uint32_t)(v) & 0xFFu) << COSIM_LANE(off), \
             0x1u << ((uint32_t)(off) & 3u))

#endif /* COSIM_PORT_H */
