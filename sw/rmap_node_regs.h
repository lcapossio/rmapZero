/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * rmap_node_axil register map.
 * GENERATED from sw/regmap.py by `python build.py regs`: do not edit.
 */
#ifndef RMAP_NODE_REGS_H
#define RMAP_NODE_REGS_H

#define RMAP_NODE_CORE_ID_VALUE  0x524D4150u
#define RMAP_NODE_VERSION_VALUE  0x00010200u
#define RMAP_NODE_APERTURE       0x100u

/* Register byte offsets */
#define RMAP_NODE_CORE_ID                    0x00u  /* RO: Core identifier, 0x524D4150 ("RMAP") */
#define RMAP_NODE_VERSION                    0x04u  /* RO: Version {major[31:16], minor[15:8], patch[7:0]} */
#define RMAP_NODE_CONTROL                    0x08u  /* RW: Control */
#define RMAP_NODE_STATUS                     0x0Cu  /* RO: Status */
#define RMAP_NODE_IRQ_ENABLE                 0x10u  /* RW: Interrupt enables, one per IRQ_STATUS bit */
#define RMAP_NODE_IRQ_STATUS                 0x14u  /* W1C: Interrupt sources: [5:0] sticky (W1C), [8:6] live */
#define RMAP_NODE_CSR_ERROR                  0x18u  /* W1C: Sticky software-error flags */
#define RMAP_NODE_TGT_CFG                    0x1Cu  /* RW: Target configuration (writable while disabled and idle) */
#define RMAP_NODE_TIMEOUT                    0x20u  /* RW: Initiator reply timeout in clock cycles, 0 = none */
#define RMAP_NODE_ACTION                     0x24u  /* WO: Actions (reads 0) */
#define RMAP_NODE_CAP0                       0x28u  /* RO: Capabilities */
#define RMAP_NODE_CAP1                       0x2Cu  /* RO: FIFO depths in entries (0 in external mode) */
#define RMAP_NODE_TX_LEVEL                   0x30u  /* RO: TX FIFO level */
#define RMAP_NODE_RX_LEVEL                   0x34u  /* RO: RX FIFO level */
#define RMAP_NODE_TXDATA                     0x38u  /* WO: Push one entry: the strobed bytes, in ascending lane order */
#define RMAP_NODE_RXDATA                     0x3Cu  /* RO: Pop the head entry (first byte in [7:0]) */
#define RMAP_NODE_CMD_ADDR                   0x40u  /* RW: Command address [31:0] */
#define RMAP_NODE_CMD_LEN                    0x44u  /* RW: Command data length [23:0] */
#define RMAP_NODE_CMD_META0                  0x48u  /* RW: Command header fields */
#define RMAP_NODE_CMD_META1                  0x4Cu  /* RW: Command header fields */
#define RMAP_NODE_RXHEAD                     0x50u  /* RO: RX FIFO head entry */
#define RMAP_NODE_TGT_LAST_STATUS            0x54u  /* RO: Last target command */
#define RMAP_NODE_ACTIVE_TID                 0x58u  /* RO: TID of the command last started */
#define RMAP_NODE_DROP_CAUSE                 0x5Cu  /* RO: Cause of the last packet discarded without a reply (0: none) */
#define RMAP_NODE_CMD_PATH(n)                (0x60u + 4u * (n))  /* RW, n = 0..7: Path bytes, byte 0 in [7:0] of CMD_PATH0 */
#define RMAP_NODE_CMD_PATH_COUNT             8u
#define RMAP_NODE_CMD_RA(n)                  (0x80u + 4u * (n))  /* RW, n = 0..2: Reply address bytes, byte 0 in [7:0] of CMD_RA0 */
#define RMAP_NODE_CMD_RA_COUNT               3u
#define RMAP_NODE_RSP_STATUS                 0x90u  /* RO: Latched response */
#define RMAP_NODE_RSP_TID                    0x94u  /* RO: Response TID [15:0] */
#define RMAP_NODE_RSP_LEN                    0x98u  /* RO: Reply data bytes delivered [23:0] */
#define RMAP_NODE_INI_DONE_COUNT             0xA0u  /* RO: Responses latched */
#define RMAP_NODE_INI_ERROR_COUNT            0xA4u  /* RO: Responses with a nonzero status or error, or aborted */
#define RMAP_NODE_INI_UNEXPECTED_COUNT       0xA8u  /* RO: Incoming packets discarded by the initiator */
#define RMAP_NODE_TGT_DONE_COUNT             0xACu  /* RO: Target commands completed */
#define RMAP_NODE_TGT_DROP_COUNT             0xB0u  /* RO: Packets dropped by the target */
#define RMAP_NODE_TGT_ERROR_COUNT            0xB4u  /* RO: Target commands completed with a nonzero status */

/* Fields: _SHIFT, _WIDTH and in-place _MASK */
/* CONTROL */
#define RMAP_NODE_CONTROL_CORE_RST_SHIFT         0u  /* Soft reset of the node and FIFOs (registers kept) */
#define RMAP_NODE_CONTROL_CORE_RST_WIDTH         1u
#define RMAP_NODE_CONTROL_CORE_RST_MASK          0x00000001u
#define RMAP_NODE_CONTROL_INI_ENABLE_SHIFT       1u  /* Initiator enable */
#define RMAP_NODE_CONTROL_INI_ENABLE_WIDTH       1u
#define RMAP_NODE_CONTROL_INI_ENABLE_MASK        0x00000002u
#define RMAP_NODE_CONTROL_TGT_ENABLE_SHIFT       2u  /* Target enable */
#define RMAP_NODE_CONTROL_TGT_ENABLE_WIDTH       1u
#define RMAP_NODE_CONTROL_TGT_ENABLE_MASK        0x00000004u
#define RMAP_NODE_CONTROL_AUTO_TID_SHIFT         3u  /* Increment CMD_META1.TID after each START */
#define RMAP_NODE_CONTROL_AUTO_TID_WIDTH         1u
#define RMAP_NODE_CONTROL_AUTO_TID_MASK          0x00000008u
/* STATUS */
#define RMAP_NODE_STATUS_BUSY_SHIFT              0u  /* Initiator command in progress */
#define RMAP_NODE_STATUS_BUSY_WIDTH              1u
#define RMAP_NODE_STATUS_BUSY_MASK               0x00000001u
#define RMAP_NODE_STATUS_DONE_SHIFT              1u  /* Response latched (= IRQ_STATUS.DONE) */
#define RMAP_NODE_STATUS_DONE_WIDTH              1u
#define RMAP_NODE_STATUS_DONE_MASK               0x00000002u
#define RMAP_NODE_STATUS_START_READY_SHIFT       2u  /* ACTION.START would be accepted (descriptor permitting) */
#define RMAP_NODE_STATUS_START_READY_WIDTH       1u
#define RMAP_NODE_STATUS_START_READY_MASK        0x00000004u
#define RMAP_NODE_STATUS_TGT_IDLE_SHIFT          3u  /* Target idle */
#define RMAP_NODE_STATUS_TGT_IDLE_WIDTH          1u
#define RMAP_NODE_STATUS_TGT_IDLE_MASK           0x00000008u
#define RMAP_NODE_STATUS_AUTH_PENDING_SHIFT      4u  /* External authorisation request outstanding */
#define RMAP_NODE_STATUS_AUTH_PENDING_WIDTH      1u
#define RMAP_NODE_STATUS_AUTH_PENDING_MASK       0x00000010u
#define RMAP_NODE_STATUS_TX_FULL_SHIFT           5u  /* TX FIFO full */
#define RMAP_NODE_STATUS_TX_FULL_WIDTH           1u
#define RMAP_NODE_STATUS_TX_FULL_MASK            0x00000020u
#define RMAP_NODE_STATUS_RX_AVAILABLE_SHIFT      6u  /* RX FIFO not empty */
#define RMAP_NODE_STATUS_RX_AVAILABLE_WIDTH      1u
#define RMAP_NODE_STATUS_RX_AVAILABLE_MASK       0x00000040u
#define RMAP_NODE_STATUS_RECOVERING_SHIFT        7u  /* Abort in progress */
#define RMAP_NODE_STATUS_RECOVERING_WIDTH        1u
#define RMAP_NODE_STATUS_RECOVERING_MASK         0x00000080u
#define RMAP_NODE_STATUS_QUIESCENT_SHIFT         8u  /* Node idle and not busy */
#define RMAP_NODE_STATUS_QUIESCENT_WIDTH         1u
#define RMAP_NODE_STATUS_QUIESCENT_MASK          0x00000100u
#define RMAP_NODE_STATUS_CORE_RST_SHIFT          9u  /* Soft reset active */
#define RMAP_NODE_STATUS_CORE_RST_WIDTH          1u
#define RMAP_NODE_STATUS_CORE_RST_MASK           0x00000200u
#define RMAP_NODE_STATUS_DMA_BUSY_SHIFT          10u  /* DMA packets of the last command still ending */
#define RMAP_NODE_STATUS_DMA_BUSY_WIDTH          1u
#define RMAP_NODE_STATUS_DMA_BUSY_MASK           0x00000400u
/* IRQ (IRQ_STATUS and IRQ_ENABLE) */
#define RMAP_NODE_IRQ_DONE_SHIFT                 0u  /* Response latched (sticky, W1C) */
#define RMAP_NODE_IRQ_DONE_WIDTH                 1u
#define RMAP_NODE_IRQ_DONE_MASK                  0x00000001u
#define RMAP_NODE_IRQ_INI_ERR_SHIFT              1u  /* Response with a nonzero status or error, or aborted (sticky, W1C) */
#define RMAP_NODE_IRQ_INI_ERR_WIDTH              1u
#define RMAP_NODE_IRQ_INI_ERR_MASK               0x00000002u
#define RMAP_NODE_IRQ_INI_UNEXP_SHIFT            2u  /* Incoming packet discarded by the initiator (sticky, W1C) */
#define RMAP_NODE_IRQ_INI_UNEXP_WIDTH            1u
#define RMAP_NODE_IRQ_INI_UNEXP_MASK             0x00000004u
#define RMAP_NODE_IRQ_TGT_DONE_SHIFT             3u  /* Target command completed (sticky, W1C) */
#define RMAP_NODE_IRQ_TGT_DONE_WIDTH             1u
#define RMAP_NODE_IRQ_TGT_DONE_MASK              0x00000008u
#define RMAP_NODE_IRQ_TGT_ERR_SHIFT              4u  /* Target command completed with a nonzero status (sticky, W1C) */
#define RMAP_NODE_IRQ_TGT_ERR_WIDTH              1u
#define RMAP_NODE_IRQ_TGT_ERR_MASK               0x00000010u
#define RMAP_NODE_IRQ_TGT_DROP_SHIFT             5u  /* Packet dropped by the target (sticky, W1C) */
#define RMAP_NODE_IRQ_TGT_DROP_WIDTH             1u
#define RMAP_NODE_IRQ_TGT_DROP_MASK              0x00000020u
#define RMAP_NODE_IRQ_CSR_ERR_SHIFT              6u  /* CSR_ERROR != 0 (live) */
#define RMAP_NODE_IRQ_CSR_ERR_WIDTH              1u
#define RMAP_NODE_IRQ_CSR_ERR_MASK               0x00000040u
#define RMAP_NODE_IRQ_RX_AVAIL_SHIFT             7u  /* RX FIFO not empty (live) */
#define RMAP_NODE_IRQ_RX_AVAIL_WIDTH             1u
#define RMAP_NODE_IRQ_RX_AVAIL_MASK              0x00000080u
#define RMAP_NODE_IRQ_TX_SPACE_SHIFT             8u  /* TX FIFO has room and the command still needs data (live) */
#define RMAP_NODE_IRQ_TX_SPACE_WIDTH             1u
#define RMAP_NODE_IRQ_TX_SPACE_MASK              0x00000100u
/* CSR_ERROR */
#define RMAP_NODE_CSR_ERROR_START_SHIFT          0u  /* START refused */
#define RMAP_NODE_CSR_ERROR_START_WIDTH          1u
#define RMAP_NODE_CSR_ERROR_START_MASK           0x00000001u
#define RMAP_NODE_CSR_ERROR_DESC_SHIFT           1u  /* START refused because of the descriptor */
#define RMAP_NODE_CSR_ERROR_DESC_WIDTH           1u
#define RMAP_NODE_CSR_ERROR_DESC_MASK            0x00000002u
#define RMAP_NODE_CSR_ERROR_BUSY_SHIFT           2u  /* Descriptor, TIMEOUT or FIFO_CLEAR write while BUSY */
#define RMAP_NODE_CSR_ERROR_BUSY_WIDTH           1u
#define RMAP_NODE_CSR_ERROR_BUSY_MASK            0x00000004u
#define RMAP_NODE_CSR_ERROR_TXOVF_SHIFT          3u  /* TXDATA write with the TX FIFO full */
#define RMAP_NODE_CSR_ERROR_TXOVF_WIDTH          1u
#define RMAP_NODE_CSR_ERROR_TXOVF_MASK           0x00000008u
#define RMAP_NODE_CSR_ERROR_TXEXC_SHIFT          4u  /* TXDATA write beyond the command's data length */
#define RMAP_NODE_CSR_ERROR_TXEXC_WIDTH          1u
#define RMAP_NODE_CSR_ERROR_TXEXC_MASK           0x00000010u
#define RMAP_NODE_CSR_ERROR_RXUND_SHIFT          5u  /* RXDATA read with the RX FIFO empty */
#define RMAP_NODE_CSR_ERROR_RXUND_WIDTH          1u
#define RMAP_NODE_CSR_ERROR_RXUND_MASK           0x00000020u
#define RMAP_NODE_CSR_ERROR_LOCKED_SHIFT         6u  /* TGT_CFG write while the target is enabled or not idle */
#define RMAP_NODE_CSR_ERROR_LOCKED_WIDTH         1u
#define RMAP_NODE_CSR_ERROR_LOCKED_MASK          0x00000040u
#define RMAP_NODE_CSR_ERROR_VALUE_SHIFT          7u  /* Reserved AUTH_MODE, or conflicting ACTION bits */
#define RMAP_NODE_CSR_ERROR_VALUE_WIDTH          1u
#define RMAP_NODE_CSR_ERROR_VALUE_MASK           0x00000080u
#define RMAP_NODE_CSR_ERROR_RST_SHIFT            8u  /* CORE_RST set while a command is in progress */
#define RMAP_NODE_CSR_ERROR_RST_WIDTH            1u
#define RMAP_NODE_CSR_ERROR_RST_MASK             0x00000100u
/* TGT_CFG */
#define RMAP_NODE_TGT_CFG_TLA_SHIFT              0u  /* Target logical address (reset 0xFE) */
#define RMAP_NODE_TGT_CFG_TLA_WIDTH              8u
#define RMAP_NODE_TGT_CFG_TLA_MASK               0x000000FFu
#define RMAP_NODE_TGT_CFG_KEY_SHIFT              8u  /* Key */
#define RMAP_NODE_TGT_CFG_KEY_WIDTH              8u
#define RMAP_NODE_TGT_CFG_KEY_MASK               0x0000FF00u
#define RMAP_NODE_TGT_CFG_AUTH_MODE_SHIFT        16u  /* 0: accept all, 1: external auth_* ports */
#define RMAP_NODE_TGT_CFG_AUTH_MODE_WIDTH        2u
#define RMAP_NODE_TGT_CFG_AUTH_MODE_MASK         0x00030000u
/* ACTION */
#define RMAP_NODE_ACTION_START_SHIFT             0u  /* Start the programmed command */
#define RMAP_NODE_ACTION_START_WIDTH             1u
#define RMAP_NODE_ACTION_START_MASK              0x00000001u
#define RMAP_NODE_ACTION_ABORT_SHIFT             1u  /* Abort the command in progress */
#define RMAP_NODE_ACTION_ABORT_WIDTH             1u
#define RMAP_NODE_ACTION_ABORT_MASK              0x00000002u
#define RMAP_NODE_ACTION_FIFO_CLEAR_SHIFT        2u  /* Empty both PIO FIFOs (idle only) */
#define RMAP_NODE_ACTION_FIFO_CLEAR_WIDTH        1u
#define RMAP_NODE_ACTION_FIFO_CLEAR_MASK         0x00000004u
#define RMAP_NODE_ACTION_STATS_CLEAR_SHIFT       3u  /* Zero the counters, TGT_LAST_STATUS.VALID and DROP_CAUSE */
#define RMAP_NODE_ACTION_STATS_CLEAR_WIDTH       1u
#define RMAP_NODE_ACTION_STATS_CLEAR_MASK        0x00000008u
/* CAP0 */
#define RMAP_NODE_CAP0_PIO_SHIFT                 0u  /* PIO FIFOs present */
#define RMAP_NODE_CAP0_PIO_WIDTH                 1u
#define RMAP_NODE_CAP0_PIO_MASK                  0x00000001u
#define RMAP_NODE_CAP0_EXT_SHIFT                 1u  /* External s_wr / m_rd streams */
#define RMAP_NODE_CAP0_EXT_WIDTH                 1u
#define RMAP_NODE_CAP0_EXT_MASK                  0x00000002u
#define RMAP_NODE_CAP0_ABORT_SHIFT               2u  /* ACTION.ABORT supported */
#define RMAP_NODE_CAP0_ABORT_WIDTH               1u
#define RMAP_NODE_CAP0_ABORT_MASK                0x00000004u
#define RMAP_NODE_CAP0_DMA_SHIFT                 3u  /* DMA on the external streams (rmap_node_axil_dma) */
#define RMAP_NODE_CAP0_DMA_WIDTH                 1u
#define RMAP_NODE_CAP0_DMA_MASK                  0x00000008u
#define RMAP_NODE_CAP0_MAX_PATH_SHIFT            8u  /* Maximum path bytes */
#define RMAP_NODE_CAP0_MAX_PATH_WIDTH            5u
#define RMAP_NODE_CAP0_MAX_PATH_MASK             0x00001F00u
#define RMAP_NODE_CAP0_VERIFY_BYTES_SHIFT        16u  /* Target verify buffer bytes */
#define RMAP_NODE_CAP0_VERIFY_BYTES_WIDTH        7u
#define RMAP_NODE_CAP0_VERIFY_BYTES_MASK         0x007F0000u
#define RMAP_NODE_CAP0_ADDR_WIDTH_SHIFT          24u  /* Target AXI address width */
#define RMAP_NODE_CAP0_ADDR_WIDTH_WIDTH          6u
#define RMAP_NODE_CAP0_ADDR_WIDTH_MASK           0x3F000000u
/* CAP1 */
#define RMAP_NODE_CAP1_TX_DEPTH_SHIFT            0u  /* TX FIFO depth */
#define RMAP_NODE_CAP1_TX_DEPTH_WIDTH            16u
#define RMAP_NODE_CAP1_TX_DEPTH_MASK             0x0000FFFFu
#define RMAP_NODE_CAP1_RX_DEPTH_SHIFT            16u  /* RX FIFO depth */
#define RMAP_NODE_CAP1_RX_DEPTH_WIDTH            16u
#define RMAP_NODE_CAP1_RX_DEPTH_MASK             0xFFFF0000u
/* TX_LEVEL */
#define RMAP_NODE_TX_LEVEL_ENTRIES_SHIFT         0u  /* Entries */
#define RMAP_NODE_TX_LEVEL_ENTRIES_WIDTH         16u
#define RMAP_NODE_TX_LEVEL_ENTRIES_MASK          0x0000FFFFu
#define RMAP_NODE_TX_LEVEL_BYTES_SHIFT           16u  /* Bytes not yet sent */
#define RMAP_NODE_TX_LEVEL_BYTES_WIDTH           16u
#define RMAP_NODE_TX_LEVEL_BYTES_MASK            0xFFFF0000u
/* RX_LEVEL */
#define RMAP_NODE_RX_LEVEL_ENTRIES_SHIFT         0u  /* Entries */
#define RMAP_NODE_RX_LEVEL_ENTRIES_WIDTH         16u
#define RMAP_NODE_RX_LEVEL_ENTRIES_MASK          0x0000FFFFu
#define RMAP_NODE_RX_LEVEL_BYTES_SHIFT           16u  /* Bytes */
#define RMAP_NODE_RX_LEVEL_BYTES_WIDTH           16u
#define RMAP_NODE_RX_LEVEL_BYTES_MASK            0xFFFF0000u
/* CMD_LEN */
#define RMAP_NODE_CMD_LEN_LEN_SHIFT              0u  /* Data length */
#define RMAP_NODE_CMD_LEN_LEN_WIDTH              24u
#define RMAP_NODE_CMD_LEN_LEN_MASK               0x00FFFFFFu
/* CMD_META0 */
#define RMAP_NODE_CMD_META0_TLA_SHIFT            0u  /* Target logical address */
#define RMAP_NODE_CMD_META0_TLA_WIDTH            8u
#define RMAP_NODE_CMD_META0_TLA_MASK             0x000000FFu
#define RMAP_NODE_CMD_META0_KEY_SHIFT            8u  /* Key */
#define RMAP_NODE_CMD_META0_KEY_WIDTH            8u
#define RMAP_NODE_CMD_META0_KEY_MASK             0x0000FF00u
#define RMAP_NODE_CMD_META0_ILA_SHIFT            16u  /* Initiator logical address */
#define RMAP_NODE_CMD_META0_ILA_WIDTH            8u
#define RMAP_NODE_CMD_META0_ILA_MASK             0x00FF0000u
#define RMAP_NODE_CMD_META0_CODE_SHIFT           24u  /* Command code {write, verify, reply, increment} */
#define RMAP_NODE_CMD_META0_CODE_WIDTH           4u
#define RMAP_NODE_CMD_META0_CODE_MASK            0x0F000000u
/* CMD_META1 */
#define RMAP_NODE_CMD_META1_TID_SHIFT            0u  /* Transaction identifier */
#define RMAP_NODE_CMD_META1_TID_WIDTH            16u
#define RMAP_NODE_CMD_META1_TID_MASK             0x0000FFFFu
#define RMAP_NODE_CMD_META1_EXT_SHIFT            16u  /* Extended address */
#define RMAP_NODE_CMD_META1_EXT_WIDTH            8u
#define RMAP_NODE_CMD_META1_EXT_MASK             0x00FF0000u
#define RMAP_NODE_CMD_META1_PATH_LEN_SHIFT       24u  /* Path bytes in CMD_PATH* */
#define RMAP_NODE_CMD_META1_PATH_LEN_WIDTH       5u
#define RMAP_NODE_CMD_META1_PATH_LEN_MASK        0x1F000000u
#define RMAP_NODE_CMD_META1_RA_WORDS_SHIFT       29u  /* Reply address words in CMD_RA* */
#define RMAP_NODE_CMD_META1_RA_WORDS_WIDTH       2u
#define RMAP_NODE_CMD_META1_RA_WORDS_MASK        0x60000000u
/* RXHEAD */
#define RMAP_NODE_RXHEAD_COUNT_SHIFT             0u  /* Bytes in the head entry (1..4) */
#define RMAP_NODE_RXHEAD_COUNT_WIDTH             3u
#define RMAP_NODE_RXHEAD_COUNT_MASK              0x00000007u
#define RMAP_NODE_RXHEAD_LAST_SHIFT              3u  /* Final entry of the reply data */
#define RMAP_NODE_RXHEAD_LAST_WIDTH              1u
#define RMAP_NODE_RXHEAD_LAST_MASK               0x00000008u
#define RMAP_NODE_RXHEAD_VALID_SHIFT             31u  /* An entry is available */
#define RMAP_NODE_RXHEAD_VALID_WIDTH             1u
#define RMAP_NODE_RXHEAD_VALID_MASK              0x80000000u
/* TGT_LAST_STATUS */
#define RMAP_NODE_TGT_LAST_STATUS_STATUS_SHIFT   0u  /* Status */
#define RMAP_NODE_TGT_LAST_STATUS_STATUS_WIDTH   8u
#define RMAP_NODE_TGT_LAST_STATUS_STATUS_MASK    0x000000FFu
#define RMAP_NODE_TGT_LAST_STATUS_VALID_SHIFT    8u  /* STATUS is valid */
#define RMAP_NODE_TGT_LAST_STATUS_VALID_WIDTH    1u
#define RMAP_NODE_TGT_LAST_STATUS_VALID_MASK     0x00000100u
/* DROP_CAUSE */
#define RMAP_NODE_DROP_CAUSE_TGT_SHIFT           0u  /* Target drop (RMAP_TGT_DROP_*) */
#define RMAP_NODE_DROP_CAUSE_TGT_WIDTH           4u
#define RMAP_NODE_DROP_CAUSE_TGT_MASK            0x0000000Fu
#define RMAP_NODE_DROP_CAUSE_INI_SHIFT           8u  /* Initiator unexpected packet (RMAP_INI_DROP_*) */
#define RMAP_NODE_DROP_CAUSE_INI_WIDTH           4u
#define RMAP_NODE_DROP_CAUSE_INI_MASK            0x00000F00u
/* RSP_STATUS */
#define RMAP_NODE_RSP_STATUS_STATUS_SHIFT        0u  /* Target status */
#define RMAP_NODE_RSP_STATUS_STATUS_WIDTH        8u
#define RMAP_NODE_RSP_STATUS_STATUS_MASK         0x000000FFu
#define RMAP_NODE_RSP_STATUS_ERR_SHIFT           8u  /* Initiator-detected errors (RMAP_NODE_RSP_ERR_*) */
#define RMAP_NODE_RSP_STATUS_ERR_WIDTH           4u
#define RMAP_NODE_RSP_STATUS_ERR_MASK            0x00000F00u
#define RMAP_NODE_RSP_STATUS_ABORTED_SHIFT       16u  /* Command aborted */
#define RMAP_NODE_RSP_STATUS_ABORTED_WIDTH       1u
#define RMAP_NODE_RSP_STATUS_ABORTED_MASK        0x00010000u

/* CODE */
#define RMAP_CODE_WRITE                          8u  /* Command code bit: write */
#define RMAP_CODE_VERIFY                         4u  /* Command code bit: verify before write */
#define RMAP_CODE_REPLY                          2u  /* Command code bit: reply */
#define RMAP_CODE_INC                            1u  /* Command code bit: incrementing address */
#define RMAP_CODE_READ                           2u  /* Read (single address) */
#define RMAP_CODE_READ_INC                       3u  /* Read, incrementing address */
#define RMAP_CODE_RMW                            7u  /* Read-modify-write (data then mask) */
/* STATUS */
#define RMAP_STATUS_OK                           0u  /* Command executed successfully */
#define RMAP_STATUS_GENERAL_ERROR                1u  /* General error */
#define RMAP_STATUS_UNUSED_TYPE_OR_CODE          2u  /* Unused packet type or command code */
#define RMAP_STATUS_INVALID_KEY                  3u  /* Invalid key */
#define RMAP_STATUS_INVALID_DATA_CRC             4u  /* Invalid data CRC */
#define RMAP_STATUS_EARLY_EOP                    5u  /* Early EOP */
#define RMAP_STATUS_TOO_MUCH_DATA                6u  /* Too much data */
#define RMAP_STATUS_EEP                          7u  /* EEP */
#define RMAP_STATUS_VERIFY_OVERRUN               9u  /* Verify buffer overrun */
#define RMAP_STATUS_NOT_AUTHORISED               10u  /* Command not implemented or not authorised */
#define RMAP_STATUS_RMW_LENGTH                   11u  /* RMW data length error */
#define RMAP_STATUS_INVALID_TLA                  12u  /* Invalid target logical address */
/* RSP_ERR */
#define RMAP_RSP_ERR_TIMEOUT                     1u  /* No matching reply within TIMEOUT */
#define RMAP_RSP_ERR_DATA_CRC                    2u  /* Reply data CRC error (the data is discarded) */
#define RMAP_RSP_ERR_TRUNCATED                   4u  /* Reply truncated by EOP/EEP (the data is discarded) */
#define RMAP_RSP_ERR_TOO_LONG                    8u  /* Reply too long (the data is discarded) */
/* TGT_DROP */
#define RMAP_TGT_DROP_HDR_CRC                    1u  /* Header CRC error */
#define RMAP_TGT_DROP_HDR_EOP                    2u  /* Incomplete header, or empty packet, ended by EOP */
#define RMAP_TGT_DROP_HDR_EEP                    3u  /* Incomplete header, or empty packet, ended by EEP */
#define RMAP_TGT_DROP_EEP_POST                   4u  /* EEP immediately after the header */
#define RMAP_TGT_DROP_REPLY                      5u  /* Reply received by the target */
#define RMAP_TGT_DROP_PROTOCOL                   6u  /* Protocol identifier is not RMAP */
/* INI_DROP */
#define RMAP_INI_DROP_HDR_CRC                    1u  /* Header CRC error */
#define RMAP_INI_DROP_HDR_EOP                    2u  /* Incomplete header, or empty packet, ended by EOP */
#define RMAP_INI_DROP_HDR_EEP                    3u  /* Incomplete header, or empty packet, ended by EEP */
#define RMAP_INI_DROP_COMMAND                    4u  /* Command received by the initiator */
#define RMAP_INI_DROP_INVALID                    5u  /* Invalid reply: reserved packet type or reserved byte not zero */
#define RMAP_INI_DROP_UNMATCHED                  6u  /* Reply matching no outstanding command */
#define RMAP_INI_DROP_PROTOCOL                   7u  /* Protocol identifier is not RMAP */

#endif /* RMAP_NODE_REGS_H */
