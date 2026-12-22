/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * AXI4-Lite block RAM, 2**ADDR_BITS bytes, byte strobes honoured. One
 * transaction at a time; a write (AW and W both present) wins over a read.
 * The address is taken modulo the RAM size, so the slave works at any base.
 */

`timescale 1ns / 1ps

module rmap_board_ram #(
    parameter integer ADDR_BITS = 14    // 16 KB
) (
    input  wire        clk,
    input  wire        rst,
    input  wire [31:0] s_axil_awaddr,
    input  wire        s_axil_awvalid,
    output wire        s_axil_awready,
    input  wire [31:0] s_axil_wdata,
    input  wire [3:0]  s_axil_wstrb,
    input  wire        s_axil_wvalid,
    output wire        s_axil_wready,
    output wire [1:0]  s_axil_bresp,
    output reg         s_axil_bvalid,
    input  wire        s_axil_bready,
    input  wire [31:0] s_axil_araddr,
    input  wire        s_axil_arvalid,
    output wire        s_axil_arready,
    output reg  [31:0] s_axil_rdata,
    output wire [1:0]  s_axil_rresp,
    output reg         s_axil_rvalid,
    input  wire        s_axil_rready
);

    localparam integer WORDS = 1 << (ADDR_BITS - 2);

    (* ram_style = "block" *) reg [31:0] mem [0:WORDS-1];

    // Free when no response is outstanding.
    wire idle = !s_axil_bvalid && !s_axil_rvalid;
    wire do_wr = idle && s_axil_awvalid && s_axil_wvalid;
    wire do_rd = idle && !do_wr && s_axil_arvalid;

    assign s_axil_awready = do_wr;
    assign s_axil_wready  = do_wr;
    assign s_axil_arready = do_rd;
    assign s_axil_bresp   = 2'b00;
    assign s_axil_rresp   = 2'b00;

    wire [ADDR_BITS-3:0] wa = s_axil_awaddr[ADDR_BITS-1:2];
    wire [ADDR_BITS-3:0] ra = s_axil_araddr[ADDR_BITS-1:2];

    wire unused_bits = &{1'b0, s_axil_awaddr[31:ADDR_BITS], s_axil_awaddr[1:0],
                         s_axil_araddr[31:ADDR_BITS], s_axil_araddr[1:0]};

    always @(posedge clk) begin
        if (do_wr) begin
            if (s_axil_wstrb[0]) mem[wa][7:0]   <= s_axil_wdata[7:0];
            if (s_axil_wstrb[1]) mem[wa][15:8]  <= s_axil_wdata[15:8];
            if (s_axil_wstrb[2]) mem[wa][23:16] <= s_axil_wdata[23:16];
            if (s_axil_wstrb[3]) mem[wa][31:24] <= s_axil_wdata[31:24];
        end
        if (do_rd)
            s_axil_rdata <= mem[ra];
    end

    always @(posedge clk) begin
        if (rst) begin
            s_axil_bvalid <= 1'b0;
            s_axil_rvalid <= 1'b0;
        end else begin
            if (do_wr)
                s_axil_bvalid <= 1'b1;
            else if (s_axil_bready)
                s_axil_bvalid <= 1'b0;
            if (do_rd)
                s_axil_rvalid <= 1'b1;
            else if (s_axil_rready)
                s_axil_rvalid <= 1'b0;
        end
    end

endmodule
