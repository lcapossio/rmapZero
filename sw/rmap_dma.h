/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Initiator commands with DMA data, for rmap_node_axil_dma. It joins the two
 * drivers: rmap_node.c for the RMAP core and axidmazero_lite.c
 * (third_party/axidmaZero/sw/baremetal) for the DMA.
 *
 * Build: compile rmap_node.c, rmap_dma.c and axidmazero_lite.c with the
 * axidmaZero include directory and its generated headers (`python build.py
 * dma-headers`) on the include path. The axidmaZero platform header applies:
 * define AXDZ_CACHE_CLEAN / AXDZ_CACHE_INVALIDATE or AXDZ_COHERENT, and
 * axdz_platform_delay_us(). This driver does the cache maintenance of the
 * data buffers; on a non-coherent system a read buffer must own its cache
 * lines.
 *
 * Target configuration, enables, timeouts and counters stay with the
 * rmap_node_* calls. While a rmap_dma_t is in use, start, poll, abort and
 * transact commands only through rmap_dma_*. Like rmap_node.h, not reentrant
 * per device.
 */
#ifndef RMAP_DMA_H
#define RMAP_DMA_H

#include "axidmazero_lite.h"
#include "rmap_node.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Return codes added to the RMAP_NODE_* ones. */
#define RMAP_DMA_ERR_DMA    (-20)  /* DMA not found, unsupported, or it does not respond */
#define RMAP_DMA_ERR_FAULT  (-21)  /* DMA bus fault (rmap_dma_t.error); recovered, command ended */

typedef struct {
    rmap_node_t      *node;
    axdz_lite_dev_t   dev;
    axdz_lite_chan_t  tx, rx;
    uint32_t          max_len;      /* most data bytes per command */
    axdz_lite_error_t error;        /* cause of the last RMAP_DMA_ERR_FAULT */
    /* Command in progress (driver state). */
    int               active;
    int               have_rsp;     /* the RMAP response is in rsp */
    int               fault;
    int               tx_pending, rx_pending;
    uint8_t          *rx_buf;
    uint32_t          rx_size;      /* bytes given to the DMA */
    uint32_t          rx_bytes;
    rmap_rsp_t        rsp;
} rmap_dma_t;

/* Take over the DMA at dma_base for an initialised node (rmap_node_init()),
 * with no command in progress. */
int rmap_dma_init(rmap_dma_t *d, rmap_node_t *node, uintptr_t dma_base);

/* Start a command without waiting.
 *  - Write and RMW codes: tx holds tx_len == cmd->len bytes.
 *  - Read and RMW codes: rx has room for the reply data (cmd->len bytes, RMW
 *    half of it) rounded up to a multiple of 4: rx_cap says how much.
 * Buffers are 4-byte aligned, reachable by the DMA, and stay valid until the
 * command completes. cmd->len <= max_len (ERR_ARG otherwise). */
int rmap_dma_start(rmap_dma_t *d, const rmap_cmd_t *cmd, const void *tx, uint32_t tx_len,
                   void *rx, uint32_t rx_cap);

/* Returns 1 and fills rsp once the response is in and the DMA has finished
 * with both buffers; 0 while in progress. The reply data of an aborted
 * command, or one with RMAP_RSP_ERR_DATA_CRC, _TRUNCATED or _TOO_LONG, is
 * discarded: rx is zeroed and rmap_dma_rx_count() returns 0.
 * On a DMA bus fault the command is aborted, the DMA channels are reset, and
 * ERR_FAULT is returned with rsp filled: the next command can start. A write
 * may or may not have reached the target. The recovery waits a bounded time;
 * ERR_DMA if it failed (then the system needs a reset). */
int rmap_dma_poll(rmap_dma_t *d, rmap_rsp_t *rsp);

/* Bytes of reply data in rx after the command completed. */
uint32_t rmap_dma_rx_count(const rmap_dma_t *d);

/* Ask for the command to be abandoned; it completes through rmap_dma_poll(). */
int rmap_dma_abort(rmap_dma_t *d);

/* Start, then poll up to max_polls times (0: no limit); if the budget runs
 * out, abort and return ERR_TIMEOUT with rsp filled. */
int rmap_dma_transact(rmap_dma_t *d, const rmap_cmd_t *cmd, const void *tx, uint32_t tx_len,
                      void *rx, uint32_t rx_cap, rmap_rsp_t *rsp, unsigned long max_polls);

#ifdef __cplusplus
}
#endif

#endif /* RMAP_DMA_H */
