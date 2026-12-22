/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * axidmaZero platform header for the board firmware. The VexRiscv has no
 * cache and one access in flight, in program order, so the barriers only
 * have to stop the compiler. The DMA reaches the board memories (not the
 * VexRiscv's private RAM), at the same addresses as the CPU.
 */
#ifndef DMA_PORT_H
#define DMA_PORT_H

#define AXDZ_COHERENT
#define AXDZ_RELEASE_BARRIER() __asm__ volatile("" : : : "memory")
#define AXDZ_ACQUIRE_BARRIER() __asm__ volatile("" : : : "memory")

#endif /* DMA_PORT_H */
