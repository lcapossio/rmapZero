/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Flat-argument entry points over the rmap_dma driver, next to cosim_shim.c
 * (same hdr and rsp layouts), on the device cosim_select() chose.
 */
#include "rmap_dma.h"

uint64_t cosim_dma_base;

rmap_node_t *cosim_dev(void);

static rmap_dma_t dma;

void cosim_dma_set_base(uint64_t base)
{
    cosim_dma_base = base;
}

int cosim_dma_init(uint32_t base, uint32_t *max_len)
{
    int rc = rmap_dma_init(&dma, cosim_dev(), base);
    *max_len = dma.max_len;
    return rc;
}

int cosim_dma_start(const uint32_t *hdr, const uint8_t *path, const uint8_t *ra,
                    const uint8_t *tx, uint32_t tx_len, uint8_t *rx, uint32_t rx_cap)
{
    rmap_cmd_t c;
    c.code = (uint8_t)hdr[0];
    c.tla = (uint8_t)hdr[1];
    c.key = (uint8_t)hdr[2];
    c.ila = (uint8_t)hdr[3];
    c.tid = (uint16_t)hdr[4];
    c.ext = (uint8_t)hdr[5];
    c.addr = hdr[6];
    c.len = hdr[7];
    c.path = path;
    c.path_len = (uint8_t)hdr[8];
    c.reply_addr = ra;
    c.reply_addr_len = (uint8_t)hdr[9];
    return rmap_dma_start(&dma, &c, tx, tx_len, rx, rx_cap);
}

/* Up to max_polls polls (0: no limit). */
int cosim_dma_poll(uint32_t *rsp, uint32_t max_polls)
{
    rmap_rsp_t r = {0, 0, 0, 0, 0};
    uint32_t k;
    int rc = 0;
    for (k = 0; rc == 0 && (max_polls == 0 || k < max_polls); k++)
        rc = rmap_dma_poll(&dma, &r);
    rsp[0] = r.status;
    rsp[1] = r.err;
    rsp[2] = r.aborted;
    rsp[3] = r.tid;
    rsp[4] = r.len;
    return rc;
}

int cosim_dma_abort(void)
{
    return rmap_dma_abort(&dma);
}

uint32_t cosim_dma_rx_count(void)
{
    return rmap_dma_rx_count(&dma);
}

/* {class, AXI response} of the last fault. */
void cosim_dma_error(uint32_t *out)
{
    out[0] = dma.error.cls;
    out[1] = dma.error.resp;
}
