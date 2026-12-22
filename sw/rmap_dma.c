/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Initiator commands with DMA data. See rmap_dma.h for the API and
 * docs/rmap_spec.md ("DMA node") for the hardware behaviour relied on:
 * after the response, STATUS.DMA_BUSY = 0 means that every packet of the
 * command has ended, so a read buffer the DMA has not touched by then never
 * will be.
 */
#include "rmap_dma.h"

#include <string.h>

/* Bound on each DMA wait: time for the memory accesses in flight. */
#define WAIT_US     1000u
#define WAIT_POLLS  100000ul

/* Errors that void the reply data (5.4.3.12, 5.5.3.13). */
#define RX_DISCARD (RMAP_RSP_ERR_DATA_CRC | RMAP_RSP_ERR_TRUNCATED | RMAP_RSP_ERR_TOO_LONG)

/* The RMAP core's status, through the node driver's register port. */
static int dma_busy(rmap_dma_t *d)
{
    return (rmap_node_status(d->node) & RMAP_NODE_STATUS_DMA_BUSY_MASK) != 0u;
}

static int bring_up(axdz_lite_chan_t *ch)
{
    return axdz_lite_configure(ch, 0, 0) == AXDZ_OK && axdz_lite_enable(ch) == AXDZ_OK;
}

/* Stop a channel and take back whatever it holds: 1 if it is DISABLED. */
static int shut_down(axdz_lite_chan_t *ch)
{
    axdz_lite_cpl_t c;
    uint32_t st = axdz_lite_state(ch);
    int rc = AXDZ_OK;
    unsigned k;

    if (st == AXDZ_LITE_QSTATE_RUNNING || st == AXDZ_LITE_QSTATE_STOPPING)
        rc = axdz_lite_stop(ch, WAIT_US);
    if (rc != AXDZ_OK && rc != AXDZ_E_FAULT)
        return 0;
    /* PENDING: a completion landed meanwhile; take it and try again. */
    for (k = 0; k < 4u; k++) {
        while (axdz_lite_poll(ch, &c) == AXDZ_OK) {
        }
        rc = axdz_lite_reset(ch, WAIT_US);
        if (rc != AXDZ_E_PENDING)
            break;
    }
    if (rc != AXDZ_OK)
        return 0;
    while (axdz_lite_reclaim(ch, &c) == AXDZ_OK) {
    }
    return 1;
}

/* The RX channel is still discarding the tail of a packet it gave up. */
static int rx_resync(const rmap_dma_t *d)
{
    uintptr_t st = d->dev.base + AXDZ_LITE_CHAN_OFFSET(AXDZ_LITE_CHAN_RX) + AXDZ_LITE_CREG_STATUS;
    return (AXDZ_MMIO_READ32(st) & AXDZ_LITE_STATUS_RESYNC_MASK) != 0u;
}

/* With no RMAP command in progress: both channels reset and running, and no
 * packet left between the cores. */
static int recover(rmap_dma_t *d)
{
    uint32_t us;

    if (!shut_down(&d->tx) || !shut_down(&d->rx))
        return 0;
    /* A packet the RX channel gave up ends first: its tail must not meet the
     * next command. */
    for (us = 0; rx_resync(d); us++) {
        if (us == WAIT_US)
            return 0;
        AXDZ_DELAY_US(1u);
    }
    /* What is left never reached the DMA (a reply offered to a faulted
     * channel) or will never come from it (a write whose read faulted). */
    if (dma_busy(d) && rmap_node_core_reset(d->node, WAIT_POLLS) != RMAP_NODE_OK)
        return 0;
    return bring_up(&d->tx) && bring_up(&d->rx);
}

int rmap_dma_init(rmap_dma_t *d, rmap_node_t *node, uintptr_t dma_base)
{
    memset(d, 0, sizeof(*d));
    d->node = node;
    if (!(node->cap0 & RMAP_NODE_CAP0_DMA_MASK))
        return RMAP_NODE_ERR_MODE;
    if (node->active || (rmap_node_status(node) & RMAP_NODE_STATUS_BUSY_MASK))
        return RMAP_NODE_ERR_BUSY;
    if (axdz_lite_probe(&d->dev, dma_base) != AXDZ_OK || d->dev.ring)
        return RMAP_DMA_ERR_DMA;
    d->max_len = d->dev.max_len < d->dev.rx_cap_max ? d->dev.max_len : d->dev.rx_cap_max;
    if (axdz_lite_chan_init(&d->tx, &d->dev, AXDZ_LITE_CHAN_TX) != AXDZ_OK ||
        axdz_lite_chan_init(&d->rx, &d->dev, AXDZ_LITE_CHAN_RX) != AXDZ_OK ||
        axdz_lite_adopt(&d->tx, WAIT_US) != AXDZ_OK || axdz_lite_adopt(&d->rx, WAIT_US) != AXDZ_OK)
        return RMAP_DMA_ERR_DMA;
    return recover(d) ? RMAP_NODE_OK : RMAP_DMA_ERR_DMA;
}

int rmap_dma_start(rmap_dma_t *d, const rmap_cmd_t *cmd, const void *tx, uint32_t tx_len,
                   void *rx, uint32_t rx_cap)
{
    uint32_t tx_need, rx_need;
    int rmw, rc;

    if (!cmd || cmd->len > d->max_len)
        return RMAP_NODE_ERR_ARG;
    rmw = cmd->code == RMAP_CODE_RMW;
    tx_need = (rmw || (cmd->code & RMAP_CODE_WRITE)) ? cmd->len : 0u;
    rx_need = rmw ? cmd->len / 2u : (cmd->code & RMAP_CODE_WRITE) ? 0u : cmd->len;
    rx_need = (rx_need + 3u) & ~3u;
    /* Nothing the DMA would refuse may be found after START. */
    if (tx_len != tx_need || rx_cap < rx_need ||
        (tx_need && (!tx || axdz_lite_check(&d->tx, AXDZ_VIRT_TO_DMA(tx), tx_need) != AXDZ_OK)) ||
        (rx_need && (!rx || axdz_lite_check(&d->rx, AXDZ_VIRT_TO_DMA(rx), rx_need) != AXDZ_OK)))
        return RMAP_NODE_ERR_ARG;
    if (d->active)
        return RMAP_NODE_ERR_BUSY;

    if (tx_need)
        AXDZ_CACHE_CLEAN(tx, (tx_need + 3u) & ~3u);
    if (rx_need)
        AXDZ_CACHE_INVALIDATE(rx, rx_need);

    rc = rmap_node_start(d->node, cmd, 0, 0, 0, 0);
    if (rc != RMAP_NODE_OK)
        return rc;
    d->active = 1;
    d->have_rsp = 0;
    d->fault = 0;
    d->rx_buf = (uint8_t *)rx;
    d->rx_size = rx_need;
    d->rx_bytes = 0;
    d->tx_pending = tx_need != 0u;
    d->rx_pending = rx_need != 0u;
    /* A channel that refuses a checked transfer has faulted: poll() aborts
     * the command and recovers. */
    if ((rx_need &&
         axdz_lite_submit_dma(&d->rx, AXDZ_VIRT_TO_DMA(rx), rx_need, 0, 0) != AXDZ_OK) ||
        (tx_need &&
         axdz_lite_submit_dma(&d->tx, AXDZ_VIRT_TO_DMA(tx), tx_need, 0, 0) != AXDZ_OK)) {
        d->fault = 1;
        rmap_node_abort(d->node);
    }
    return RMAP_NODE_OK;
}

/* A bus fault on either channel: note it once, and abort the command, which
 * would wait for the DMA for ever. */
static void check_fault(rmap_dma_t *d)
{
    if (d->fault || !(AXDZ_MMIO_READ32(d->dev.base + AXDZ_LITE_REG_GLOBAL_STATUS) &
                      AXDZ_LITE_GLOBAL_STATUS_ANY_FAULT_MASK))
        return;
    d->fault = 1;
    if (!d->have_rsp)
        rmap_node_abort(d->node);
}

/* End of a command: discard the reply data unless it is good. */
static int finish(rmap_dma_t *d, rmap_rsp_t *rsp, int rc)
{
    *rsp = d->rsp;
    d->active = 0;
    d->tx_pending = d->rx_pending = 0;
    if (d->rx_size)
        AXDZ_CACHE_INVALIDATE(d->rx_buf, d->rx_size);
    if (rc == 1 && !d->rsp.aborted && !(d->rsp.err & RX_DISCARD)) {
        if (d->rx_bytes == d->rsp.len)
            return 1;
        rc = RMAP_NODE_ERR_STATE;       /* the two cores disagree */
    }
    d->rx_bytes = 0;
    if (d->rx_size) {
        memset(d->rx_buf, 0, d->rx_size);
        AXDZ_CACHE_CLEAN(d->rx_buf, d->rx_size);
    }
    return rc;
}

int rmap_dma_poll(rmap_dma_t *d, rmap_rsp_t *rsp)
{
    axdz_lite_cpl_t c;
    int rc;

    if (!d->active)
        return RMAP_NODE_ERR_STATE;
    if (!d->have_rsp) {
        rc = rmap_node_poll(d->node, &d->rsp);
        if (rc < 0)
            return rc;
        d->have_rsp = rc;
    }
    check_fault(d);
    if (!d->have_rsp)
        return 0;

    if (d->fault) {
        const axdz_lite_chan_t *ch =
            axdz_lite_state(&d->tx) == AXDZ_LITE_QSTATE_FAULT ? &d->tx : &d->rx;
        axdz_lite_error(ch, &d->error);
        return finish(d, rsp, recover(d) ? RMAP_DMA_ERR_FAULT : RMAP_DMA_ERR_DMA);
    }

    if (dma_busy(d))
        return 0;                       /* the packets are still ending */
    if (d->tx_pending) {
        if (axdz_lite_poll(&d->tx, &c) != AXDZ_OK)
            return 0;
        d->tx_pending = 0;
    }
    if (d->rx_pending) {
        if (axdz_lite_poll(&d->rx, &c) == AXDZ_OK) {
            d->rx_bytes = c.bytes;
        } else if (d->rsp.len != 0u) {
            return 0;                   /* the last bytes are being written */
        } else {
            /* Perhaps no reply data came. A stop lets a packet already
             * taken finish; an untouched buffer comes back unused. */
            rc = axdz_lite_stop(&d->rx, WAIT_US);
            if (rc == AXDZ_E_FAULT)
                return 0;               /* seen by the next call */
            if (rc != AXDZ_OK)
                return finish(d, rsp, RMAP_DMA_ERR_DMA);
            if (axdz_lite_poll(&d->rx, &c) == AXDZ_OK)
                d->rx_bytes = c.bytes;
            if (!shut_down(&d->rx) || !bring_up(&d->rx))
                return finish(d, rsp, RMAP_DMA_ERR_DMA);
        }
        d->rx_pending = 0;
    }
    return finish(d, rsp, 1);
}

uint32_t rmap_dma_rx_count(const rmap_dma_t *d)
{
    return d->rx_bytes;
}

int rmap_dma_abort(rmap_dma_t *d)
{
    if (!d->active)
        return RMAP_NODE_ERR_STATE;
    if (!d->have_rsp)
        rmap_node_abort(d->node);
    return RMAP_NODE_OK;
}

static int poll_for(rmap_dma_t *d, rmap_rsp_t *rsp, unsigned long max_polls)
{
    unsigned long k;
    for (k = 0; max_polls == 0 || k < max_polls; k++) {
        int rc = rmap_dma_poll(d, rsp);
        if (rc != 0)
            return rc;
    }
    return 0;
}

int rmap_dma_transact(rmap_dma_t *d, const rmap_cmd_t *cmd, const void *tx, uint32_t tx_len,
                      void *rx, uint32_t rx_cap, rmap_rsp_t *rsp, unsigned long max_polls)
{
    int rc = rmap_dma_start(d, cmd, tx, tx_len, rx, rx_cap);
    if (rc != RMAP_NODE_OK)
        return rc;
    rc = poll_for(d, rsp, max_polls);
    if (rc != 0)
        return rc == 1 ? RMAP_NODE_OK : rc;
    rmap_dma_abort(d);
    rc = poll_for(d, rsp, max_polls);
    return rc < 0 ? rc : RMAP_NODE_ERR_TIMEOUT;
}
