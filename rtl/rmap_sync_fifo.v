/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Single-clock first-word-fall-through FIFO.
 *
 * Generic, inferred storage (asynchronous read: distributed / LUT RAM on
 * AMD 7-series and later). This is the vendor wrapper point: replace the
 * body with a vendor FIFO primitive if needed, keeping the interface:
 *   - rd_data is the head entry while !empty; rd_en pops it.
 *   - wr_en pushes wr_data while !full (ignored when full).
 *   - clr empties the FIFO (synchronous, like rst); it wins over wr/rd.
 *   - count = number of entries held (0 .. 2**DEPTH_LOG2).
 * The storage array is not reset.
 */

`timescale 1ns / 1ps

module rmap_sync_fifo #(
    parameter integer WIDTH      = 36,
    parameter integer DEPTH_LOG2 = 6
) (
    input  wire                  clk,
    input  wire                  rst,
    input  wire                  clr,

    input  wire [WIDTH-1:0]      wr_data,
    input  wire                  wr_en,
    output wire                  full,

    output wire [WIDTH-1:0]      rd_data,
    input  wire                  rd_en,
    output wire                  empty,

    output wire [DEPTH_LOG2:0]   count
);

    localparam integer DEPTH = 1 << DEPTH_LOG2;

    reg [WIDTH-1:0]    mem [0:DEPTH-1];
    reg [DEPTH_LOG2:0] wptr;
    reg [DEPTH_LOG2:0] rptr;

    assign count   = wptr - rptr;
    assign full    = count[DEPTH_LOG2];
    assign empty   = (wptr == rptr);
    assign rd_data = mem[rptr[DEPTH_LOG2-1:0]];

    always @(posedge clk) begin
        if (wr_en && !full)
            mem[wptr[DEPTH_LOG2-1:0]] <= wr_data;
    end

    always @(posedge clk) begin
        if (rst || clr) begin
            wptr <= {(DEPTH_LOG2+1){1'b0}};
            rptr <= {(DEPTH_LOG2+1){1'b0}};
        end else begin
            if (wr_en && !full)
                wptr <= wptr + 1'b1;
            if (rd_en && !empty)
                rptr <= rptr + 1'b1;
        end
    end

endmodule
