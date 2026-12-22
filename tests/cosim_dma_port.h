/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * axidmaZero platform header for the co-simulation: register accesses go to
 * the callbacks of cosim_port.h, and the DMA address of a buffer is its
 * pointer less cosim_dma_base (the simulated memory is a Python-owned array).
 */
#ifndef COSIM_DMA_PORT_H
#define COSIM_DMA_PORT_H

#include "cosim_port.h"

extern uint64_t cosim_dma_base;

#define AXDZ_MMIO_READ32(addr)       cosim_rd((uint32_t)(addr))
#define AXDZ_MMIO_WRITE32(addr, val) cosim_wr((uint32_t)(addr), (uint32_t)(val), 0xFu)
#define AXDZ_VIRT_TO_DMA(ptr)        ((uint64_t)(uintptr_t)(ptr) - cosim_dma_base)
#define AXDZ_DELAY_US(us)            ((void)(us)) /* the register reads take the time */
#define AXDZ_COHERENT

#endif /* COSIM_DMA_PORT_H */
