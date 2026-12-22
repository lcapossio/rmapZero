/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * rmap_node_axil bare-metal driver. See rmap_node.h for the API and the
 * register-access port, docs/rmap_spec.md for the register semantics.
 */
#include "rmap_node.h"

#ifdef RMAP_NODE_PORT_HEADER
#include RMAP_NODE_PORT_HEADER
#else
/* Memory-mapped registers, little-endian CPU. */
#define RMAP_NODE_RD32(n, off)    (*(volatile const uint32_t *)((n)->base + (off)))
#define RMAP_NODE_WR32(n, off, v) (*(volatile uint32_t *)((n)->base + (off)) = (uint32_t)(v))
#define RMAP_NODE_WR16(n, off, v) (*(volatile uint16_t *)((n)->base + (off)) = (uint16_t)(v))
#define RMAP_NODE_WR8(n, off, v)  (*(volatile uint8_t *)((n)->base + (off)) = (uint8_t)(v))
#endif

/* Field value of v: GET(v, STATUS_BUSY). */
#define GET(v, f) (((v) & RMAP_NODE_##f##_MASK) >> RMAP_NODE_##f##_SHIFT)
#define BIT(f)    RMAP_NODE_##f##_MASK

static uint32_t rd(rmap_node_t *n, uint32_t off)
{
    return RMAP_NODE_RD32(n, off);
}

static void wr(rmap_node_t *n, uint32_t off, uint32_t v)
{
    RMAP_NODE_WR32(n, off, v);
}

/* Little-endian word from up to four bytes (missing bytes 0). */
static uint32_t le_word(const uint8_t *p, uint32_t count)
{
    uint32_t w = 0;
    uint32_t k;
    for (k = 0; k < count && k < 4u; k++)
        w |= (uint32_t)p[k] << (8u * k);
    return w;
}

/* Wait for (STATUS & mask) == value; max_polls 0: no limit. */
static int wait_status(rmap_node_t *n, uint32_t mask, uint32_t value, unsigned long max_polls)
{
    unsigned long k;
    for (k = 0; max_polls == 0 || k < max_polls; k++)
        if ((rd(n, RMAP_NODE_STATUS) & mask) == value)
            return 1;
    return 0;
}

int rmap_node_init(rmap_node_t *n, uintptr_t base)
{
    uint32_t cap1;

    n->base = base;
    n->version = 0;
    n->cap0 = 0;
    n->pio = 0;
    n->tx_depth = n->rx_depth = n->max_path = 0;
    n->csr_error = 0;
    n->active = 0;
    n->tx = 0;
    n->rx = 0;
    n->tx_len = n->tx_sent = 0;
    n->rx_cap = n->rx_got = n->rx_dropped = 0;

    if (rd(n, RMAP_NODE_CORE_ID) != RMAP_NODE_CORE_ID_VALUE)
        return RMAP_NODE_ERR_ID;
    n->version = rd(n, RMAP_NODE_VERSION);
    if ((n->version >> 16) != (RMAP_NODE_VERSION_VALUE >> 16))
        return RMAP_NODE_ERR_ID;
    n->cap0 = rd(n, RMAP_NODE_CAP0);
    n->pio = (n->cap0 & BIT(CAP0_PIO)) != 0;
    n->max_path = GET(n->cap0, CAP0_MAX_PATH);
    cap1 = rd(n, RMAP_NODE_CAP1);
    n->tx_depth = GET(cap1, CAP1_TX_DEPTH);
    n->rx_depth = GET(cap1, CAP1_RX_DEPTH);
    return RMAP_NODE_OK;
}

void rmap_node_set_enables(rmap_node_t *n, int ini, int tgt, int auto_tid)
{
    wr(n, RMAP_NODE_CONTROL, (ini ? BIT(CONTROL_INI_ENABLE) : 0u) |
                             (tgt ? BIT(CONTROL_TGT_ENABLE) : 0u) |
                             (auto_tid ? BIT(CONTROL_AUTO_TID) : 0u));
}

int rmap_node_target_config(rmap_node_t *n, uint8_t tla, uint8_t key, unsigned auth_mode,
                            unsigned long max_polls)
{
    const uint32_t flags = BIT(CSR_ERROR_LOCKED) | BIT(CSR_ERROR_VALUE);
    uint32_t e;

    if (auth_mode > 1u)
        return RMAP_NODE_ERR_ARG;
    wr(n, RMAP_NODE_CONTROL, rd(n, RMAP_NODE_CONTROL) & ~BIT(CONTROL_TGT_ENABLE));
    if (!wait_status(n, BIT(STATUS_TGT_IDLE), BIT(STATUS_TGT_IDLE), max_polls))
        return RMAP_NODE_ERR_LOCKED;
    wr(n, RMAP_NODE_CSR_ERROR, flags);
    wr(n, RMAP_NODE_TGT_CFG, (uint32_t)tla << RMAP_NODE_TGT_CFG_TLA_SHIFT |
                             (uint32_t)key << RMAP_NODE_TGT_CFG_KEY_SHIFT |
                             (uint32_t)auth_mode << RMAP_NODE_TGT_CFG_AUTH_MODE_SHIFT);
    e = rd(n, RMAP_NODE_CSR_ERROR) & flags;
    if (e) {
        n->csr_error = e;
        wr(n, RMAP_NODE_CSR_ERROR, e);
        return (e & BIT(CSR_ERROR_LOCKED)) ? RMAP_NODE_ERR_LOCKED : RMAP_NODE_ERR_ARG;
    }
    return RMAP_NODE_OK;
}

int rmap_node_set_timeout(rmap_node_t *n, uint32_t cycles)
{
    if (n->active || (rd(n, RMAP_NODE_STATUS) & BIT(STATUS_BUSY)))
        return RMAP_NODE_ERR_BUSY;
    wr(n, RMAP_NODE_TIMEOUT, cycles);
    return RMAP_NODE_OK;
}

/* Push write data, at most `entries` TXDATA writes. A 1..3-byte tail goes
 * out as a 16-bit and/or an 8-bit write (one entry each). */
static void push_tx(rmap_node_t *n, unsigned entries)
{
    while (entries && n->tx_sent < n->tx_len) {
        const uint8_t *p = n->tx + n->tx_sent;
        uint32_t left = n->tx_len - n->tx_sent;
        if (left >= 4u) {
            wr(n, RMAP_NODE_TXDATA, le_word(p, 4));
            n->tx_sent += 4u;
        } else if (left >= 2u) {
            RMAP_NODE_WR16(n, RMAP_NODE_TXDATA, le_word(p, 2));
            n->tx_sent += 2u;
        } else {
            RMAP_NODE_WR8(n, RMAP_NODE_TXDATA, p[0]);
            n->tx_sent += 1u;
        }
        entries--;
    }
}

/* Drain at most `entries` RX entries into the caller's buffer. */
static void drain_rx(rmap_node_t *n, unsigned entries)
{
    while (entries--) {
        uint32_t head = rd(n, RMAP_NODE_RXHEAD);
        uint32_t w, count, k;
        if (!(head & BIT(RXHEAD_VALID)))
            break;
        w = rd(n, RMAP_NODE_RXDATA);
        count = GET(head, RXHEAD_COUNT);
        for (k = 0; k < count; k++) {
            if (n->rx_got < n->rx_cap)
                n->rx[n->rx_got++] = (uint8_t)(w >> (8u * k));
            else
                n->rx_dropped++;
        }
    }
}

/* Reply data errors: the reply data is discarded (5.4.3.12, 5.5.3.13). */
#define RX_DISCARD (RMAP_RSP_ERR_DATA_CRC | RMAP_RSP_ERR_TRUNCATED | RMAP_RSP_ERR_TOO_LONG)

/* Discard the read data stored for the command: zero it, count none. */
static void discard_rx(rmap_node_t *n)
{
    uint32_t k;
    for (k = 0; k < n->rx_got; k++)
        n->rx[k] = 0;
    n->rx_got = n->rx_dropped = 0;
}

int rmap_node_start(rmap_node_t *n, const rmap_cmd_t *cmd, const uint8_t *tx, uint32_t tx_len,
                    uint8_t *rx, uint32_t rx_cap)
{
    const uint32_t flags = BIT(CSR_ERROR_START) | BIT(CSR_ERROR_DESC) | BIT(CSR_ERROR_BUSY) |
                           BIT(CSR_ERROR_TXOVF) | BIT(CSR_ERROR_TXEXC);
    uint8_t ra[12];
    uint32_t st, e, k, ra_words, pad;
    int data;

    if (!cmd || cmd->code > 0xFu || cmd->len > 0xFFFFFFu || cmd->path_len > n->max_path ||
        (cmd->path_len && !cmd->path) || cmd->reply_addr_len > 12u ||
        (cmd->reply_addr_len && !cmd->reply_addr) || (rx_cap && !rx))
        return RMAP_NODE_ERR_ARG;
    data = (cmd->code & RMAP_CODE_WRITE) || cmd->code == RMAP_CODE_RMW;
    if (!n->pio) {
        if (tx || tx_len || rx_cap)
            return RMAP_NODE_ERR_MODE;
    } else if (data ? (tx_len != cmd->len || (tx_len && !tx)) : tx_len != 0u) {
        return RMAP_NODE_ERR_ARG;
    }
    if (n->active)
        return RMAP_NODE_ERR_BUSY;
    st = rd(n, RMAP_NODE_STATUS);
    if (st & (BIT(STATUS_BUSY) | BIT(STATUS_DONE)))
        return RMAP_NODE_ERR_BUSY;
    /* Leftovers (data pushed or received outside the driver) would be
     * counted against this command, or block START. */
    if (n->pio && (rd(n, RMAP_NODE_TX_LEVEL) || rd(n, RMAP_NODE_RX_LEVEL)))
        wr(n, RMAP_NODE_ACTION, BIT(ACTION_FIFO_CLEAR));
    wr(n, RMAP_NODE_CSR_ERROR, flags);

    /* Descriptor. */
    for (k = 0; 4u * k < cmd->path_len; k++)
        wr(n, RMAP_NODE_CMD_PATH(k), le_word(cmd->path + 4u * k, cmd->path_len - 4u * k));
    ra_words = (cmd->reply_addr_len + 3u) / 4u;
    pad = 4u * ra_words - cmd->reply_addr_len;
    for (k = 0; k < 4u * ra_words; k++)
        ra[k] = k < pad ? 0u : cmd->reply_addr[k - pad];
    for (k = 0; k < ra_words; k++)
        wr(n, RMAP_NODE_CMD_RA(k), le_word(ra + 4u * k, 4));
    wr(n, RMAP_NODE_CMD_ADDR, cmd->addr);
    wr(n, RMAP_NODE_CMD_LEN, cmd->len);
    wr(n, RMAP_NODE_CMD_META0, (uint32_t)cmd->tla << RMAP_NODE_CMD_META0_TLA_SHIFT |
                               (uint32_t)cmd->key << RMAP_NODE_CMD_META0_KEY_SHIFT |
                               (uint32_t)cmd->ila << RMAP_NODE_CMD_META0_ILA_SHIFT |
                               (uint32_t)cmd->code << RMAP_NODE_CMD_META0_CODE_SHIFT);
    wr(n, RMAP_NODE_CMD_META1, (uint32_t)cmd->tid << RMAP_NODE_CMD_META1_TID_SHIFT |
                               (uint32_t)cmd->ext << RMAP_NODE_CMD_META1_EXT_SHIFT |
                               (uint32_t)cmd->path_len << RMAP_NODE_CMD_META1_PATH_LEN_SHIFT |
                               ra_words << RMAP_NODE_CMD_META1_RA_WORDS_SHIFT);

    n->tx = tx;
    n->tx_len = tx_len;
    n->tx_sent = 0;
    n->rx = rx;
    n->rx_cap = rx_cap;
    n->rx_got = n->rx_dropped = 0;
    push_tx(n, n->tx_depth);                 /* preload, at most the FIFO depth */

    wr(n, RMAP_NODE_ACTION, BIT(ACTION_START));
    e = rd(n, RMAP_NODE_CSR_ERROR) & flags;
    if (e & (BIT(CSR_ERROR_START) | BIT(CSR_ERROR_DESC))) {
        n->csr_error = e;
        wr(n, RMAP_NODE_CSR_ERROR, e);
        if (n->pio)
            wr(n, RMAP_NODE_ACTION, BIT(ACTION_FIFO_CLEAR));
        return RMAP_NODE_ERR_START;
    }
    n->active = 1;
    return RMAP_NODE_OK;
}

int rmap_node_poll(rmap_node_t *n, rmap_rsp_t *rsp)
{
    uint32_t st, rs;

    if (!n->active)
        return RMAP_NODE_ERR_STATE;
    if (n->pio) {
        if (n->tx_sent < n->tx_len) {
            uint32_t used = GET(rd(n, RMAP_NODE_TX_LEVEL), TX_LEVEL_ENTRIES);
            if (used < n->tx_depth)
                push_tx(n, n->tx_depth - used);
        }
        drain_rx(n, n->rx_depth);
    }
    st = rd(n, RMAP_NODE_STATUS);
    if (!(st & BIT(STATUS_DONE)) || (n->pio && (st & BIT(STATUS_RX_AVAILABLE))))
        return 0;

    rs = rd(n, RMAP_NODE_RSP_STATUS);
    rsp->status = (uint8_t)GET(rs, RSP_STATUS_STATUS);
    rsp->err = (uint8_t)GET(rs, RSP_STATUS_ERR);
    rsp->aborted = (uint8_t)GET(rs, RSP_STATUS_ABORTED);
    rsp->tid = (uint16_t)rd(n, RMAP_NODE_RSP_TID);
    rsp->len = rd(n, RMAP_NODE_RSP_LEN) & 0xFFFFFFu;
    wr(n, RMAP_NODE_IRQ_STATUS, BIT(IRQ_DONE));
    n->active = 0;
    if (!n->pio)
        return 1;
    if (rsp->aborted || (rsp->err & RX_DISCARD)) {
        discard_rx(n);
        return 1;
    }
    if (rsp->len != n->rx_got + n->rx_dropped)
        return RMAP_NODE_ERR_STATE;
    return n->rx_dropped ? RMAP_NODE_ERR_RXOVF : 1;
}

uint32_t rmap_node_rx_count(const rmap_node_t *n)
{
    return n->rx_got;
}

uint32_t rmap_node_rx_dropped(const rmap_node_t *n)
{
    return n->rx_dropped;
}

int rmap_node_abort(rmap_node_t *n)
{
    if (!n->active)
        return RMAP_NODE_ERR_STATE;
    wr(n, RMAP_NODE_ACTION, BIT(ACTION_ABORT));
    return RMAP_NODE_OK;
}

/* Poll up to max_polls times (0: no limit): 1 done, 0 budget exhausted,
 * < 0 error (ERR_RXOVF: done). */
static int poll_for(rmap_node_t *n, rmap_rsp_t *rsp, unsigned long max_polls)
{
    unsigned long k;
    for (k = 0; max_polls == 0 || k < max_polls; k++) {
        int rc = rmap_node_poll(n, rsp);
        if (rc != 0)
            return rc;
    }
    return 0;
}

int rmap_node_transact(rmap_node_t *n, const rmap_cmd_t *cmd, const uint8_t *tx, uint32_t tx_len,
                       uint8_t *rx, uint32_t rx_cap, rmap_rsp_t *rsp, unsigned long max_polls)
{
    int rc = rmap_node_start(n, cmd, tx, tx_len, rx, rx_cap);
    if (rc != RMAP_NODE_OK)
        return rc;
    rc = poll_for(n, rsp, max_polls);
    if (rc != 0)
        return rc == 1 ? RMAP_NODE_OK : rc;
    /* Budget exhausted: abort, then take the response (one always follows,
     * unless the link refuses even the EEP; the command then stays active). */
    rmap_node_abort(n);
    rc = poll_for(n, rsp, max_polls);
    return (rc < 0 && rc != RMAP_NODE_ERR_RXOVF) ? rc : RMAP_NODE_ERR_TIMEOUT;
}

int rmap_node_core_reset(rmap_node_t *n, unsigned long max_polls)
{
    uint32_t ctl;
    int ok;

    if (n->active || (rd(n, RMAP_NODE_STATUS) & BIT(STATUS_BUSY)))
        return RMAP_NODE_ERR_BUSY;
    ctl = rd(n, RMAP_NODE_CONTROL) & ~BIT(CONTROL_CORE_RST);
    wr(n, RMAP_NODE_CONTROL, ctl | BIT(CONTROL_CORE_RST));
    if (rd(n, RMAP_NODE_CSR_ERROR) & BIT(CSR_ERROR_RST)) {
        n->csr_error = BIT(CSR_ERROR_RST);
        wr(n, RMAP_NODE_CSR_ERROR, BIT(CSR_ERROR_RST));
        return RMAP_NODE_ERR_BUSY;
    }
    ok = wait_status(n, BIT(STATUS_CORE_RST), BIT(STATUS_CORE_RST), max_polls);
    wr(n, RMAP_NODE_CONTROL, ctl);
    return ok ? RMAP_NODE_OK : RMAP_NODE_ERR_TIMEOUT;
}

void rmap_node_irq_enable(rmap_node_t *n, uint32_t mask)
{
    wr(n, RMAP_NODE_IRQ_ENABLE, mask);
}

uint32_t rmap_node_irq_status(rmap_node_t *n)
{
    return rd(n, RMAP_NODE_IRQ_STATUS);
}

void rmap_node_irq_ack(rmap_node_t *n, uint32_t mask)
{
    wr(n, RMAP_NODE_IRQ_STATUS, mask);
}

uint32_t rmap_node_status(rmap_node_t *n)
{
    return rd(n, RMAP_NODE_STATUS);
}

uint32_t rmap_node_csr_error(rmap_node_t *n, int clear)
{
    uint32_t e = rd(n, RMAP_NODE_CSR_ERROR);
    if (clear && e)
        wr(n, RMAP_NODE_CSR_ERROR, e);
    return e;
}

void rmap_node_counters(rmap_node_t *n, rmap_node_counters_t *c)
{
    uint32_t d;

    c->ini_done = rd(n, RMAP_NODE_INI_DONE_COUNT);
    c->ini_error = rd(n, RMAP_NODE_INI_ERROR_COUNT);
    c->ini_unexpected = rd(n, RMAP_NODE_INI_UNEXPECTED_COUNT);
    c->tgt_done = rd(n, RMAP_NODE_TGT_DONE_COUNT);
    c->tgt_drop = rd(n, RMAP_NODE_TGT_DROP_COUNT);
    c->tgt_error = rd(n, RMAP_NODE_TGT_ERROR_COUNT);
    d = rd(n, RMAP_NODE_DROP_CAUSE);
    c->tgt_drop_cause = (uint8_t)GET(d, DROP_CAUSE_TGT);
    c->ini_drop_cause = (uint8_t)GET(d, DROP_CAUSE_INI);
}

void rmap_node_clear_counters(rmap_node_t *n)
{
    wr(n, RMAP_NODE_ACTION, BIT(ACTION_STATS_CLEAR));
}

int rmap_node_target_last_status(rmap_node_t *n)
{
    uint32_t v = rd(n, RMAP_NODE_TGT_LAST_STATUS);
    return (v & BIT(TGT_LAST_STATUS_VALID)) ? (int)GET(v, TGT_LAST_STATUS_STATUS) : -1;
}
