/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Lint stand-in for the Libero-generated PF_CCC_C0 (50 MHz in, 100 MHz out),
 * so that mpfs_disco_rmap_top elaborates without Libero. Not used by the
 * Libero build, which generates the real core. The clock is passed through
 * unchanged and the PLL reports lock.
 */

`timescale 1ns / 1ps

module PF_CCC_C0 (
    input  wire PLL_POWERDOWN_N_0,
    input  wire REF_CLK_0,
    output wire OUT0_FABCLK_0,
    output wire PLL_LOCK_0
);

    assign OUT0_FABCLK_0 = REF_CLK_0;
    assign PLL_LOCK_0    = PLL_POWERDOWN_N_0;

endmodule
