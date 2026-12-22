/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * RMAP CRC-8 single-byte update (ECSS-E-ST-50-52C).
 *
 * Polynomial x^8 + x^2 + x + 1, bits processed LSB first (reflected form
 * 0xE0), initial value 0x00, no final XOR. crc_out equals the standard's
 * lookup table entry RMAP_CRCTable[crc_in ^ data]. Running the CRC over a
 * field followed by its own CRC byte yields 0x00.
 *
 * Purely combinational: eight shift/XOR stages, which synthesise to one
 * 8-input XOR tree per output bit (no carry chain, no state).
 */

`timescale 1ns / 1ps

module rmap_crc8 (
    input  wire [7:0] crc_in,
    input  wire [7:0] data,
    output wire [7:0] crc_out
);

    function [7:0] crc8_byte;
        input [7:0] crc;
        input [7:0] d;
        reg   [7:0] c;
        integer     i;
        begin
            c = crc ^ d;
            for (i = 0; i < 8; i = i + 1)
                c = c[0] ? ((c >> 1) ^ 8'hE0) : (c >> 1);
            crc8_byte = c;
        end
    endfunction

    assign crc_out = crc8_byte(crc_in, data);

endmodule
