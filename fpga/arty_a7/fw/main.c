/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Arty A7 board self-test firmware (VexRiscv, RV32I, bare metal).
 *
 * Brings both SpaceWire links up, then has each node run RMAP commands
 * against the other: writes (plain and verified), reads, a
 * read-modify-write and a command with a wrong key, checking reply data
 * against what landed in the target memory and the target memory against the
 * bus. Node A moves its data by DMA (sw/rmap_dma.c), node B by PIO
 * (sw/rmap_node.c). Then it times a 2 KB write and read of each at the full
 * link rate, for BOARD_REPORT. Results go to the console (UART) and to
 * the FW_STATUS / FW_DETAIL system registers. Afterwards the firmware stays
 * off the bus except for FW_CMD, so the host can drive the nodes over JTAG;
 * writing FW_CMD_SELFTEST runs the test again.
 */

#include <stdint.h>

#include <string.h>

#include "board_map.h"
#include "rmap_dma.h"
#include "rmap_node.h"

#define REG32(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
#define SYS(off)    REG32(BOARD_SYS_BASE + (off))
#define CYCLES()    REG32(0x10000000u)

/* Link bring-up budget, clock cycles (20 ms at 100 MHz). */
#define LINK_TIMEOUT 2000000u

typedef struct {
    const char  *name;
    rmap_node_t  node;
    uintptr_t    spw;
    uintptr_t    mem;
    uint8_t      la;
    uint8_t      key;
} side_t;

static side_t side_a = {"A", {0}, BOARD_SPW_A_BASE, BOARD_MEM_A_BASE,
                        BOARD_NODE_A_LA, BOARD_NODE_A_KEY};
static side_t side_b = {"B", {0}, BOARD_SPW_B_BASE, BOARD_MEM_B_BASE,
                        BOARD_NODE_B_LA, BOARD_NODE_B_KEY};

static rmap_dma_t dma_a;                /* node A's DMA */
#define DMA_TX ((uint8_t *)(uintptr_t)BOARD_DMA_TX)
#define DMA_RX ((uint8_t *)(uintptr_t)BOARD_DMA_RX)

/* Node B's side of the throughput measurement. */
static uint32_t pio_tx[BOARD_DMA_BUF_SIZE / 4u], pio_rx[BOARD_DMA_BUF_SIZE / 4u];

static uint32_t runs;
static uint16_t next_tid = 1;

/* For the drivers, and gcc may emit calls to them. */
void *memset(void *d, int c, size_t n)
{
    uint8_t *p = d;
    while (n--)
        *p++ = (uint8_t)c;
    return d;
}

void *memcpy(void *d, const void *s, size_t n)
{
    uint8_t *p = d;
    const uint8_t *q = s;
    while (n--)
        *p++ = *q++;
    return d;
}

/* ---- console ---------------------------------------------------------- */

static void putc_(char c)
{
    while (SYS(BOARD_SYS_UART) & 1u)
        ;
    SYS(BOARD_SYS_UART) = (uint8_t)c;
}

static void puts_(const char *s)
{
    while (*s) {
        if (*s == '\n')
            putc_('\r');
        putc_(*s++);
    }
}

static void puthex(uint32_t v)
{
    static const char digits[] = "0123456789ABCDEF";
    int i;
    puts_("0x");
    for (i = 28; i >= 0; i -= 4)
        putc_(digits[(v >> i) & 0xFu]);
}

static void putdec(uint32_t v)
{
    char b[10];
    int i = 0;
    do {
        b[i++] = (char)('0' + v % 10u);
        v /= 10u;
    } while (v);
    while (i)
        putc_(b[--i]);
}

/* ---- status ----------------------------------------------------------- */

static void status(uint32_t step, uint32_t state)
{
    SYS(BOARD_SYS_FW_STATUS) = (runs << 16) | ((step & 0xFFu) << 8) | (state & 0xFFu);
}

static int fail(uint32_t step, const char *what, uint32_t detail)
{
    SYS(BOARD_SYS_FW_DETAIL) = detail;
    status(step, BOARD_FW_STATE_FAIL);
    SYS(BOARD_SYS_LED) = 0x8u;
    puts_("FAIL step ");
    puthex(step);
    puts_(": ");
    puts_(what);
    puts_(" ");
    puthex(detail);
    puts_("\n");
    return -1;
}

/* ---- helpers ---------------------------------------------------------- */

static void fill(uint8_t *p, uint32_t n, uint32_t seed)
{
    uint32_t i;
    for (i = 0; i < n; i++) {
        seed = seed * 1103515245u + 12345u;
        p[i] = (uint8_t)(seed >> 16);
    }
}

static int same(const uint8_t *a, const uint8_t *b, uint32_t n)
{
    uint32_t i;
    for (i = 0; i < n; i++)
        if (a[i] != b[i])
            return 0;
    return 1;
}

/* Bytes of the target memory as the bus sees them (byte loads). */
static int mem_is(uintptr_t addr, const uint8_t *want, uint32_t n)
{
    uint32_t i;
    for (i = 0; i < n; i++)
        if (*(volatile const uint8_t *)(addr + i) != want[i])
            return 0;
    return 1;
}

/* The same for the 2 KB buffers, by words (a bus access per byte is slow). */
static void fill_words(uint32_t *p, uint32_t n, uint32_t seed)
{
    uint32_t i;
    for (i = 0; i < n; i++) {
        seed ^= seed << 13;             /* xorshift32: seed must not be 0 */
        seed ^= seed >> 17;
        seed ^= seed << 5;
        p[i] = seed;
    }
}

static int same_words(const volatile uint32_t *a, const uint32_t *b, uint32_t n)
{
    uint32_t i;
    for (i = 0; i < n; i++)
        if (a[i] != b[i])
            return 0;
    return 1;
}

/* axidmaZero's bounded waits. */
void axdz_platform_delay_us(uint32_t us)
{
    uint32_t t0 = CYCLES();
    while (CYCLES() - t0 < us * 100u)
        ;
}

/* One RMAP command from src's initiator to dst's target. Node A's data goes
 * through its DMA buffers; tx and rx may be those buffers themselves. */
static int rmap(side_t *src, side_t *dst, uint8_t code, uint8_t key, uint32_t addr,
                uint32_t len, const uint8_t *tx, uint8_t *rx, uint32_t rx_cap, rmap_rsp_t *rsp)
{
    rmap_cmd_t c;
    memset(&c, 0, sizeof c);
    c.code = code;
    c.tla = dst->la;
    c.key = key;
    c.ila = src->la;
    c.tid = next_tid++;
    c.addr = addr;
    c.len = len;
    if (src == &side_a) {
        int rc;
        if (len > BOARD_DMA_BUF_SIZE)
            return RMAP_NODE_ERR_ARG;
        if (tx && tx != DMA_TX)
            memcpy(DMA_TX, tx, len);
        rc = rmap_dma_transact(&dma_a, &c, tx ? DMA_TX : 0, tx ? len : 0,
                               rx ? DMA_RX : 0, rx_cap, rsp, 0);
        if (rx && rx != DMA_RX && rc == RMAP_NODE_OK)
            memcpy(rx, DMA_RX, rmap_dma_rx_count(&dma_a));
        return rc;
    }
    return rmap_node_transact(&src->node, &c, tx, tx ? len : 0, rx, rx_cap, rsp, 0);
}

static int ok(int rc, const rmap_rsp_t *r, uint32_t len)
{
    return rc == RMAP_NODE_OK && !r->aborted && r->err == 0 && r->status == RMAP_STATUS_OK &&
           r->len == len;
}

/* ---- test steps ------------------------------------------------------- */

static int setup(side_t *s, uint32_t step)
{
    int rc = rmap_node_init(&s->node, s == &side_a ? BOARD_NODE_A_BASE : BOARD_NODE_B_BASE);
    if (rc != RMAP_NODE_OK)
        return fail(step, "node init", (uint32_t)rc);
    if (s == &side_a) {
        rc = rmap_dma_init(&dma_a, &s->node, BOARD_DMA_A_BASE);
        if (rc != RMAP_NODE_OK)
            return fail(step, "DMA init", (uint32_t)rc);
    }
    rc = rmap_node_target_config(&s->node, s->la, s->key, 0, 100000);
    if (rc != RMAP_NODE_OK)
        return fail(step, "target config", (uint32_t)rc);
    rc = rmap_node_set_timeout(&s->node, 1000000u);
    if (rc != RMAP_NODE_OK)
        return fail(step, "set timeout", (uint32_t)rc);
    rmap_node_set_enables(&s->node, 1, 1, 0);
    if (REG32(s->spw + BOARD_SPW_CORE_ID) != BOARD_SPW_CORE_ID_VALUE)
        return fail(step, "SpaceWire core ID", REG32(s->spw + BOARD_SPW_CORE_ID));
    REG32(s->spw + BOARD_SPW_TXDIVCNT) = BOARD_SPW_TXDIV;
    REG32(s->spw + BOARD_SPW_CONTROL) = BOARD_SPW_CTRL_AUTOSTART | BOARD_SPW_CTRL_LINKSTART;
    return 0;
}

static int links_up(uint32_t step)
{
    uint32_t t0 = CYCLES();
    for (;;) {
        uint32_t sa = REG32(side_a.spw + BOARD_SPW_STATUS);
        uint32_t sb = REG32(side_b.spw + BOARD_SPW_STATUS);
        if ((sa & sb & BOARD_SPW_STATUS_RUNNING) != 0u) {
            SYS(BOARD_SYS_LED) = 0x3u;
            return 0;
        }
        if (CYCLES() - t0 > LINK_TIMEOUT)
            return fail(step, "link not running", (sa << 16) | (sb & 0xFFFFu));
    }
}

static int exchange(side_t *src, side_t *dst, uint32_t step)
{
    uint8_t tx[64], rx[64], rmw[8];
    rmap_rsp_t r;
    uint32_t off = 0x100u + ((runs & 7u) << 10);    /* move around between runs */
    uintptr_t base = dst->mem + off;
    int rc;

    /* Start from a known window (the RAM is not initialised). */
    for (rc = 0; rc < 0x100; rc += 4)
        REG32(base + (uint32_t)rc) = 0;

    puts_("  ");
    puts_(src->name);
    puts_(" -> ");
    puts_(dst->name);
    puts_("\n");

    /* Write 23 bytes at an odd address, read them back, check the memory. */
    fill(tx, 23, step * 7u + runs);
    rc = rmap(src, dst, RMAP_CODE_WRITE | RMAP_CODE_REPLY | RMAP_CODE_INC, dst->key,
              (uint32_t)base + 1u, 23, tx, 0, 0, &r);
    if (!ok(rc, &r, 0))
        return fail(step, "write", ((uint32_t)rc << 16) | ((uint32_t)r.err << 8) | r.status);
    if (!mem_is(base + 1u, tx, 23))
        return fail(step + 1, "memory after write", REG32(base));
    rc = rmap(src, dst, RMAP_CODE_READ_INC, dst->key, (uint32_t)base + 1u, 23, 0, rx,
              sizeof rx, &r);
    if (!ok(rc, &r, 23) || !same(rx, tx, 23))
        return fail(step + 2, "read back", ((uint32_t)rc << 16) | ((uint32_t)r.err << 8) | r.status);

    /* Verified write of 8 bytes, then a 64-byte read across it. */
    fill(tx, 8, step * 13u + runs);
    rc = rmap(src, dst, RMAP_CODE_WRITE | RMAP_CODE_VERIFY | RMAP_CODE_REPLY | RMAP_CODE_INC,
              dst->key, (uint32_t)base + 0x40u, 8, tx, 0, 0, &r);
    if (!ok(rc, &r, 0) || !mem_is(base + 0x40u, tx, 8))
        return fail(step + 3, "verified write", ((uint32_t)rc << 16) | r.status);
    rc = rmap(src, dst, RMAP_CODE_READ_INC, dst->key, (uint32_t)base + 0x20u, 64, 0, rx,
              sizeof rx, &r);
    if (!ok(rc, &r, 64) || !same(rx + 0x20, tx, 8) || !mem_is(base + 0x20u, rx, 64))
        return fail(step + 4, "64-byte read", ((uint32_t)rc << 16) | r.status);

    /* Read-modify-write: new = (data & mask) | (old & ~mask), bytes 0 and 2. */
    REG32(base + 0x80u) = 0x11223344u;
    rmw[0] = 0xAA; rmw[1] = 0xBB; rmw[2] = 0xCC; rmw[3] = 0xDD;   /* data */
    rmw[4] = 0xFF; rmw[5] = 0x00; rmw[6] = 0xFF; rmw[7] = 0x00;   /* mask */
    rc = rmap(src, dst, RMAP_CODE_RMW, dst->key, (uint32_t)base + 0x80u, 8, rmw, rx,
              sizeof rx, &r);
    if (!ok(rc, &r, 4) || rx[0] != 0x44 || rx[1] != 0x33 || rx[2] != 0x22 || rx[3] != 0x11)
        return fail(step + 5, "RMW reply", ((uint32_t)rc << 16) | r.status);
    if (REG32(base + 0x80u) != 0x11CC33AAu)
        return fail(step + 6, "RMW result", REG32(base + 0x80u));

    /* Wrong key: the target must refuse with INVALID_KEY and touch nothing. */
    rc = rmap(src, dst, RMAP_CODE_WRITE | RMAP_CODE_REPLY | RMAP_CODE_INC,
              (uint8_t)(dst->key ^ 0xFFu), (uint32_t)base + 0x40u, 8, rmw, 0, 0, &r);
    if (rc != RMAP_NODE_OK || r.aborted || r.status != RMAP_STATUS_INVALID_KEY ||
        !mem_is(base + 0x40u, tx, 8))
        return fail(step + 7, "wrong key", ((uint32_t)rc << 16) | r.status);

    /* The target reaches the whole system map: read the system ID. */
    rc = rmap(src, dst, RMAP_CODE_READ_INC, dst->key, BOARD_SYS_BASE + BOARD_SYS_ID, 4, 0, rx,
              sizeof rx, &r);
    if (!ok(rc, &r, 4) || rx[0] != 'S' || rx[1] != 'B' || rx[2] != 'M' || rx[3] != 'R')
        return fail(step + 8, "system ID over RMAP", ((uint32_t)rc << 16) | r.status);
    return 0;
}

static void set_link_rate(uint32_t txdiv)
{
    REG32(side_a.spw + BOARD_SPW_TXDIVCNT) = txdiv;
    REG32(side_b.spw + BOARD_SPW_TXDIVCNT) = txdiv;
}

/* Time one BOARD_DMA_BUF_SIZE write and one read of the same data by src's
 * initiator, and check it. */
static int measure(side_t *src, side_t *dst, uint32_t *tx, uint32_t *rx, uint32_t *clocks,
                   uint32_t step)
{
    const uint32_t n = BOARD_DMA_BUF_SIZE;
    uintptr_t addr = dst->mem + 0x2000u;
    rmap_rsp_t r;
    uint32_t t0;
    int rc;

    if (dst == &side_a)
        addr = BOARD_DMA_RX;            /* node A's DMA is idle meanwhile */
    fill_words(tx, n / 4u, step + runs);
    t0 = CYCLES();
    rc = rmap(src, dst, RMAP_CODE_WRITE | RMAP_CODE_REPLY | RMAP_CODE_INC, dst->key,
              (uint32_t)addr, n, (const uint8_t *)tx, 0, 0, &r);
    clocks[0] = CYCLES() - t0;
    if (!ok(rc, &r, 0) || !same_words(&REG32(addr), tx, n / 4u))
        return fail(step, "2 KB write", ((uint32_t)rc << 16) | ((uint32_t)r.err << 8) | r.status);
    t0 = CYCLES();
    rc = rmap(src, dst, RMAP_CODE_READ_INC, dst->key, (uint32_t)addr, n, 0,
              (uint8_t *)rx, n, &r);
    clocks[1] = CYCLES() - t0;
    if (!ok(rc, &r, n) || !same_words(rx, tx, n / 4u))
        return fail(step + 1, "2 KB read",
                    ((uint32_t)rc << 16) | ((uint32_t)r.err << 8) | r.status);
    return 0;
}

static int throughput(uint32_t step)
{
    static const char *const name[4] = {"DMA write", "DMA read ", "PIO write", "PIO read "};
    volatile uint32_t *report = &REG32(BOARD_REPORT);
    uint32_t clocks[4];
    int rc, i;

    set_link_rate(BOARD_SPW_TXDIV_FAST);
    rc = measure(&side_a, &side_b, (uint32_t *)(uintptr_t)BOARD_DMA_TX,
                 (uint32_t *)(uintptr_t)BOARD_DMA_RX, &clocks[0], step);
    if (rc == 0)
        rc = measure(&side_b, &side_a, pio_tx, pio_rx, &clocks[2], step + 2);
    set_link_rate(BOARD_SPW_TXDIV);
    if (rc != 0)
        return rc;
    report[BOARD_REPORT_BYTES] = BOARD_DMA_BUF_SIZE;
    for (i = 0; i < 4; i++) {
        report[BOARD_REPORT_DMA_WRITE + (uint32_t)i] = clocks[i];
        puts_("  ");
        puts_(name[i]);
        puts_(" 2 KB: ");
        putdec(clocks[i]);
        puts_(" clocks\n");
    }
    return 0;
}

static int selftest(void)
{
    uint32_t id = SYS(BOARD_SYS_ID);
    runs++;
    status(0, BOARD_FW_STATE_RUNNING);
    SYS(BOARD_SYS_FW_DETAIL) = 0;
    SYS(BOARD_SYS_LED) = 0;
    puts_("\nrmapZero board self-test, run ");
    puthex(runs);
    puts_("\n");
    if (id != BOARD_SYS_ID_VALUE)
        return fail(1, "system ID", id);
    if (setup(&side_a, 2) || setup(&side_b, 3) || links_up(4))
        return -1;
    puts_("  links running\n");
    if (exchange(&side_a, &side_b, 0x10) || exchange(&side_b, &side_a, 0x20) ||
        throughput(0x30))
        return -1;
    status(0, BOARD_FW_STATE_PASS);
    SYS(BOARD_SYS_LED) = 0x7u;
    puts_("PASS\n");
    return 0;
}

int main(void)
{
    selftest();
    for (;;) {
        if (SYS(BOARD_SYS_FW_CMD) == BOARD_FW_CMD_SELFTEST) {
            SYS(BOARD_SYS_FW_CMD) = 0;
            selftest();
        }
    }
}
