/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Bare-metal C99 driver for rmap_node_axil (docs/rmap_spec.md, "AXI-Lite
 * node"): target configuration, initiator commands with PIO data, abort,
 * soft reset, interrupts and counters.
 *
 * One rmap_node_t per core; all state lives in it (no globals). The driver
 * is not reentrant per device: serialise calls on one device, e.g. call
 * rmap_node_poll() either from the interrupt handler or from the main loop.
 *
 * Register access
 * ---------------
 * By default the registers are memory mapped at base, on a little-endian
 * CPU (MicroBlaze, Arm, RISC-V). TXDATA tails of 1..3 bytes are written with
 * 8- and 16-bit stores, so the AXI path to the core must preserve WSTRB for
 * narrow writes. For anything else (a big-endian CPU, a bridge, a
 * simulator), compile rmap_node.c with -DRMAP_NODE_PORT_HEADER='"file.h"';
 * that header must define, for (rmap_node_t *n, uint32_t off, value):
 *   RMAP_NODE_RD32(n, off)        32-bit read of the register at byte offset off
 *   RMAP_NODE_WR32(n, off, v)     32-bit write (WSTRB 0xF)
 *   RMAP_NODE_WR16(n, off, v)     16-bit write: v[15:0] to byte lanes off&3, +1
 *   RMAP_NODE_WR8(n, off, v)      8-bit write: v[7:0] to byte lane off&3
 * rmap_node_t.ctx is free for the port's use.
 */
#ifndef RMAP_NODE_H
#define RMAP_NODE_H

#include <stddef.h>
#include <stdint.h>

#include "rmap_node_regs.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Return codes (negative: error). */
#define RMAP_NODE_OK            0
#define RMAP_NODE_ERR_ID       (-1)  /* CORE_ID mismatch or unsupported major version */
#define RMAP_NODE_ERR_ARG      (-2)  /* invalid argument (path, reply address, length, data) */
#define RMAP_NODE_ERR_MODE     (-3)  /* PIO data requested on a core without PIO FIFOs */
#define RMAP_NODE_ERR_BUSY     (-4)  /* command in progress, or an unread response (DONE) */
#define RMAP_NODE_ERR_START    (-5)  /* START refused: see rmap_node_t.csr_error */
#define RMAP_NODE_ERR_TIMEOUT  (-6)  /* poll budget exhausted (transact: the command was aborted) */
#define RMAP_NODE_ERR_RXOVF    (-7)  /* reply data larger than the buffer: excess dropped */
#define RMAP_NODE_ERR_LOCKED   (-8)  /* TGT_CFG refused (target busy) */
#define RMAP_NODE_ERR_STATE    (-9)  /* no command started, or inconsistent response */

/* An RMAP command. */
typedef struct {
    uint8_t        code;            /* RMAP_CODE_* bits: {write, verify, reply, increment} */
    uint8_t        tla;             /* target logical address */
    uint8_t        key;
    uint8_t        ila;             /* initiator logical address */
    uint16_t       tid;             /* transaction ID: use distinct IDs for successive commands */
    uint8_t        ext;             /* extended address */
    uint32_t       addr;
    uint32_t       len;             /* data length (24 bits); RMW: data + mask bytes */
    const uint8_t *path;            /* target SpaceWire address, path_len bytes */
    uint8_t        path_len;        /* <= CAP0.MAX_PATH */
    const uint8_t *reply_addr;      /* reply address, reply_addr_len bytes (0..12); the driver */
    uint8_t        reply_addr_len;  /* pads it with leading 0x00 to whole words */
} rmap_cmd_t;

/* The response to a command. */
typedef struct {
    uint8_t  status;    /* target status (RMAP_STATUS_*) */
    uint8_t  err;       /* initiator-detected errors (RMAP_RSP_ERR_*) */
    uint8_t  aborted;   /* 1: aborted (status, err and len are 0) */
    uint16_t tid;
    uint32_t len;       /* reply data bytes delivered */
} rmap_rsp_t;

typedef struct {
    uint32_t ini_done, ini_error, ini_unexpected;
    uint32_t tgt_done, tgt_drop, tgt_error;
    /* Cause of the last packet discarded without a reply, 0: none
     * (DROP_CAUSE: RMAP_TGT_DROP_*, RMAP_INI_DROP_*). */
    uint8_t  tgt_drop_cause, ini_drop_cause;
} rmap_node_counters_t;

typedef struct {
    uintptr_t base;         /* register base address */
    void     *ctx;          /* free for a custom port */
    /* From rmap_node_init(). */
    uint32_t  version;
    uint32_t  cap0;
    int       pio;          /* PIO FIFOs present */
    unsigned  tx_depth;     /* FIFO depths in 32-bit entries (0 without PIO) */
    unsigned  rx_depth;
    unsigned  max_path;
    /* Last CSR_ERROR flags seen by a failed call. */
    uint32_t  csr_error;
    /* Command in progress (driver state). */
    int            active;
    const uint8_t *tx;
    uint32_t       tx_len, tx_sent;
    uint8_t       *rx;
    uint32_t       rx_cap, rx_got, rx_dropped;
} rmap_node_t;

/* Probe the core at base: check CORE_ID and the major version, read the
 * capabilities. Leaves the configuration untouched. */
int rmap_node_init(rmap_node_t *n, uintptr_t base);

/* Initiator enable, target enable and AUTO_TID (CONTROL; CORE_RST is
 * written 0). */
void rmap_node_set_enables(rmap_node_t *n, int ini, int tgt, int auto_tid);

/* Target logical address, key and authorisation mode (0: accept all, 1:
 * external auth_* ports). Disables the target and waits up to max_polls
 * STATUS reads for it to go idle (0: no limit); the target is left
 * disabled: re-enable it with rmap_node_set_enables(). */
int rmap_node_target_config(rmap_node_t *n, uint8_t tla, uint8_t key, unsigned auth_mode,
                            unsigned long max_polls);

/* Reply timeout in clock cycles (0: none). ERR_BUSY while a command runs. */
int rmap_node_set_timeout(rmap_node_t *n, uint32_t cycles);

/* Start a command without waiting. Write and RMW codes need tx_len ==
 * cmd->len bytes of data in tx; read data goes to rx (up to rx_cap bytes,
 * the rest is dropped). tx and rx must stay valid until the command
 * completes. Without PIO, pass no tx/rx: the data moves on s_wr / m_rd
 * (with a DMA: use rmap_dma.h).
 * The caller must take the previous response first (ERR_BUSY otherwise). */
int rmap_node_start(rmap_node_t *n, const rmap_cmd_t *cmd, const uint8_t *tx, uint32_t tx_len,
                    uint8_t *rx, uint32_t rx_cap);

/* Advance the command: push write data, drain read data, and when the
 * response is latched, fill rsp, acknowledge DONE and return 1. Returns 0
 * while in progress. Bounded work per call; call it from the main loop or
 * from the interrupt handler (IRQ_TX_SPACE, IRQ_RX_AVAIL, IRQ_DONE). Read
 * data of an aborted command, or one with RMAP_RSP_ERR_DATA_CRC,
 * _TRUNCATED or _TOO_LONG, is discarded: the bytes stored in rx are zeroed
 * and rmap_node_rx_count() returns 0 (rsp->len still gives the bytes the
 * core delivered). Returns ERR_RXOVF (rsp filled) if data was dropped. */
int rmap_node_poll(rmap_node_t *n, rmap_rsp_t *rsp);

/* Bytes of read data stored and dropped so far for the current command. */
uint32_t rmap_node_rx_count(const rmap_node_t *n);
uint32_t rmap_node_rx_dropped(const rmap_node_t *n);

/* Ask the initiator to abandon the command in progress. The command still
 * completes through rmap_node_poll(): check rsp.aborted, a response
 * committed before the abort is delivered normally. */
int rmap_node_abort(rmap_node_t *n);

/* Run a command to completion: start, then poll up to max_polls times (0:
 * no limit). If the budget runs out, the command is aborted, its response
 * taken, and ERR_TIMEOUT returned with rsp filled. Reply timeouts are the
 * core's TIMEOUT register (rsp->err). */
int rmap_node_transact(rmap_node_t *n, const rmap_cmd_t *cmd, const uint8_t *tx, uint32_t tx_len,
                       uint8_t *rx, uint32_t rx_cap, rmap_rsp_t *rsp, unsigned long max_polls);

/* Soft reset (CONTROL.CORE_RST): waits up to max_polls STATUS reads (0: no
 * limit) for the node to go quiescent and the reset to assert, then
 * releases it. Configuration, enables and counters are kept. ERR_BUSY if a
 * command is in progress (abort it first); ERR_TIMEOUT if the node did not
 * go quiescent (the request is withdrawn). */
int rmap_node_core_reset(rmap_node_t *n, unsigned long max_polls);

/* Interrupts: IRQ_ENABLE, IRQ_STATUS and W1C acknowledge
 * (RMAP_NODE_IRQ_*_MASK). Don't acknowledge DONE behind rmap_node_poll()'s
 * back: that discards the response. */
void     rmap_node_irq_enable(rmap_node_t *n, uint32_t mask);
uint32_t rmap_node_irq_status(rmap_node_t *n);
void     rmap_node_irq_ack(rmap_node_t *n, uint32_t mask);

/* The STATUS register (RMAP_NODE_STATUS_*_MASK). */
uint32_t rmap_node_status(rmap_node_t *n);

/* CSR_ERROR flags; clear != 0 clears the ones returned. */
uint32_t rmap_node_csr_error(rmap_node_t *n, int clear);

void rmap_node_counters(rmap_node_t *n, rmap_node_counters_t *c);
void rmap_node_clear_counters(rmap_node_t *n);

/* Status of the last command the target completed, or -1 if none since
 * reset or the last counter clear. */
int rmap_node_target_last_status(rmap_node_t *n);

#ifdef __cplusplus
}
#endif

#endif /* RMAP_NODE_H */
