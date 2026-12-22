/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * GENERATED from fpga/arty_a7/board_map.py by `python build.py fw`: do not edit.
 * Arty A7 board system address map and firmware protocol.
 */
#ifndef BOARD_MAP_H
#define BOARD_MAP_H

#define BOARD_SYS_BASE 0x40000000u
#define BOARD_SYS_SIZE 0x1000u
#define BOARD_NODE_A_BASE 0x40010000u
#define BOARD_NODE_A_SIZE 0x1000u
#define BOARD_SPW_A_BASE 0x40011000u
#define BOARD_SPW_A_SIZE 0x1000u
#define BOARD_NODE_B_BASE 0x40020000u
#define BOARD_NODE_B_SIZE 0x1000u
#define BOARD_SPW_B_BASE 0x40021000u
#define BOARD_SPW_B_SIZE 0x1000u
#define BOARD_DMA_A_BASE 0x40030000u
#define BOARD_DMA_A_SIZE 0x10000u
#define BOARD_MEM_A_BASE 0x40040000u
#define BOARD_MEM_A_SIZE 0x4000u
#define BOARD_MEM_B_BASE 0x40050000u
#define BOARD_MEM_B_SIZE 0x4000u

#define BOARD_SYS_ID_VALUE      0x524D4253u
#define BOARD_SYS_VERSION_VALUE 0x00010100u
#define BOARD_SYS_ID 0x00u
#define BOARD_SYS_VERSION 0x04u
#define BOARD_SYS_SCRATCH 0x08u
#define BOARD_SYS_LED 0x0Cu
#define BOARD_SYS_FW_CMD 0x10u
#define BOARD_SYS_FW_STATUS 0x14u
#define BOARD_SYS_FW_DETAIL 0x18u
#define BOARD_SYS_UART 0x1Cu
#define BOARD_SYS_CLOCK_HZ 0x20u
#define BOARD_SYS_INPUTS 0x24u

#define BOARD_SPW_CORE_ID 0x00u
#define BOARD_SPW_CONTROL 0x08u
#define BOARD_SPW_STATUS 0x0Cu
#define BOARD_SPW_TXDIVCNT 0x10u
#define BOARD_SPW_CORE_ID_VALUE  0x53505752u
#define BOARD_SPW_CTRL_AUTOSTART 0x2u
#define BOARD_SPW_CTRL_LINKSTART 0x4u
#define BOARD_SPW_STATUS_RUNNING 0x4u
#define BOARD_SPW_TXDIV          9u
#define BOARD_SPW_TXDIV_FAST     0u

#define BOARD_DMA_TX       0x40042000u
#define BOARD_DMA_RX       0x40042800u
#define BOARD_DMA_BUF_SIZE 0x800u
#define BOARD_REPORT       0x40043F00u
#define BOARD_REPORT_BYTES 0u
#define BOARD_REPORT_DMA_WRITE 1u
#define BOARD_REPORT_DMA_READ 2u
#define BOARD_REPORT_PIO_WRITE 3u
#define BOARD_REPORT_PIO_READ 4u

#define BOARD_FW_CMD_SELFTEST  0x1u
#define BOARD_FW_STATE_IDLE 0x0u
#define BOARD_FW_STATE_RUNNING 0x1u
#define BOARD_FW_STATE_PASS 0x2u
#define BOARD_FW_STATE_FAIL 0x3u

#define BOARD_NODE_A_LA  0x10u
#define BOARD_NODE_A_KEY 0x0Au
#define BOARD_NODE_B_LA  0x20u
#define BOARD_NODE_B_KEY 0x0Bu

#endif /* BOARD_MAP_H */
