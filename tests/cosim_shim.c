/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Flat-argument entry points over the rmap_node driver, loaded with ctypes by
 * the co-simulation (tests/cocotb_rmap_driver.py, tests/cocotb_rmap_board.py)
 * and by the board hardware test (fpga/arty_a7/test_board_hw.py). Two device
 * slots, chosen with cosim_select(); every call acts on the selected one.
 * Commands are hdr[10] = {code, tla, key, ila, tid, ext, addr, len, path_len,
 * reply_addr_len}, responses rsp[5] = {status, err, aborted, tid, len}.
 */
#include "rmap_node.h"

#include "cosim_port.h"

cosim_rd_fn cosim_rd;
cosim_wr_fn cosim_wr;

static rmap_node_t devs[2];
static rmap_node_t *dev = &devs[0];

void cosim_set_io(cosim_rd_fn rd, cosim_wr_fn wr)
{
    cosim_rd = rd;
    cosim_wr = wr;
}

static void make_cmd(rmap_cmd_t *c, const uint32_t *hdr, const uint8_t *path, const uint8_t *ra)
{
    c->code = (uint8_t)hdr[0];
    c->tla = (uint8_t)hdr[1];
    c->key = (uint8_t)hdr[2];
    c->ila = (uint8_t)hdr[3];
    c->tid = (uint16_t)hdr[4];
    c->ext = (uint8_t)hdr[5];
    c->addr = hdr[6];
    c->len = hdr[7];
    c->path = path;
    c->path_len = (uint8_t)hdr[8];
    c->reply_addr = ra;
    c->reply_addr_len = (uint8_t)hdr[9];
}

static void put_rsp(uint32_t *out, const rmap_rsp_t *r)
{
    out[0] = r->status;
    out[1] = r->err;
    out[2] = r->aborted;
    out[3] = r->tid;
    out[4] = r->len;
}

void cosim_select(uint32_t idx)
{
    dev = &devs[idx & 1u];
}

/* The selected device, for the other shims of the library. */
rmap_node_t *cosim_dev(void)
{
    return dev;
}

/* caps[6] = {version, cap0, pio, tx_depth, rx_depth, max_path}. The
 * callbacks see base + register offset. */
int cosim_init_at(uint32_t base, uint32_t *caps)
{
    int rc = rmap_node_init(dev, base);
    caps[0] = dev->version;
    caps[1] = dev->cap0;
    caps[2] = (uint32_t)dev->pio;
    caps[3] = dev->tx_depth;
    caps[4] = dev->rx_depth;
    caps[5] = dev->max_path;
    return rc;
}

int cosim_init(uint32_t *caps)
{
    return cosim_init_at(0, caps);
}

void cosim_set_enables(int ini, int tgt, int auto_tid)
{
    rmap_node_set_enables(dev, ini, tgt, auto_tid);
}

int cosim_target_config(uint32_t tla, uint32_t key, uint32_t auth_mode, uint32_t max_polls)
{
    return rmap_node_target_config(dev, (uint8_t)tla, (uint8_t)key, auth_mode, max_polls);
}

int cosim_set_timeout(uint32_t cycles)
{
    return rmap_node_set_timeout(dev, cycles);
}

int cosim_start(const uint32_t *hdr, const uint8_t *path, const uint8_t *ra,
                const uint8_t *tx, uint32_t tx_len, uint8_t *rx, uint32_t rx_cap)
{
    rmap_cmd_t c;
    make_cmd(&c, hdr, path, ra);
    return rmap_node_start(dev, &c, tx, tx_len, rx, rx_cap);
}

int cosim_poll(uint32_t *rsp)
{
    rmap_rsp_t r = {0, 0, 0, 0, 0};
    int rc = rmap_node_poll(dev, &r);
    put_rsp(rsp, &r);
    return rc;
}

int cosim_transact(const uint32_t *hdr, const uint8_t *path, const uint8_t *ra,
                   const uint8_t *tx, uint32_t tx_len, uint8_t *rx, uint32_t rx_cap,
                   uint32_t *rsp, uint32_t max_polls)
{
    rmap_cmd_t c;
    rmap_rsp_t r = {0, 0, 0, 0, 0};
    int rc;
    make_cmd(&c, hdr, path, ra);
    rc = rmap_node_transact(dev, &c, tx, tx_len, rx, rx_cap, &r, max_polls);
    put_rsp(rsp, &r);
    return rc;
}

int cosim_abort(void)
{
    return rmap_node_abort(dev);
}

int cosim_core_reset(uint32_t max_polls)
{
    return rmap_node_core_reset(dev, max_polls);
}

uint32_t cosim_rx_count(void)
{
    return rmap_node_rx_count(dev);
}

uint32_t cosim_rx_dropped(void)
{
    return rmap_node_rx_dropped(dev);
}

uint32_t cosim_last_csr_error(void)
{
    return dev->csr_error;
}

int cosim_active(void)
{
    return dev->active;
}

void cosim_irq_enable(uint32_t mask)
{
    rmap_node_irq_enable(dev, mask);
}

uint32_t cosim_irq_status(void)
{
    return rmap_node_irq_status(dev);
}

uint32_t cosim_csr_error(int clear)
{
    return rmap_node_csr_error(dev, clear);
}

/* out[6] = {ini_done, ini_error, ini_unexpected, tgt_done, tgt_drop, tgt_error} */
void cosim_counters(uint32_t *out)
{
    rmap_node_counters_t c;
    rmap_node_counters(dev, &c);
    out[0] = c.ini_done;
    out[1] = c.ini_error;
    out[2] = c.ini_unexpected;
    out[3] = c.tgt_done;
    out[4] = c.tgt_drop;
    out[5] = c.tgt_error;
    out[6] = c.tgt_drop_cause;
    out[7] = c.ini_drop_cause;
}

void cosim_clear_counters(void)
{
    rmap_node_clear_counters(dev);
}

int cosim_target_last_status(void)
{
    return rmap_node_target_last_status(dev);
}
