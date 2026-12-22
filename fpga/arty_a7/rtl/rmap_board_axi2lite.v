/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * AXI4 to AXI4-Lite bridge for the board debug port: each AXI4 burst is
 * split into one AXI4-Lite transaction per beat. One burst per direction at
 * a time; reads and writes are independent.
 *
 * Writes: every W beat becomes an AW+W pair with the beat's address and
 * strobes; the single B carries the worst of the beat responses (DECERR >
 * SLVERR > OKAY). Reads: every beat is an AR, its R is passed on with RLAST
 * on the last beat. Beat addresses follow AXI4 for FIXED and INCR (an
 * unaligned INCR start continues from the next aligned address); WRAP is
 * treated as INCR. WLAST is not checked: the burst length is AWLEN + 1.
 */

`timescale 1ns / 1ps

module rmap_board_axi2lite #(
    parameter integer ID_WIDTH = 1
) (
    input  wire                clk,
    input  wire                rst,
    // AXI4 slave
    input  wire [ID_WIDTH-1:0] s_awid,
    input  wire [31:0]         s_awaddr,
    input  wire [7:0]          s_awlen,
    input  wire [2:0]          s_awsize,
    input  wire [1:0]          s_awburst,
    input  wire [2:0]          s_awprot,
    input  wire                s_awvalid,
    output wire                s_awready,
    input  wire [31:0]         s_wdata,
    input  wire [3:0]          s_wstrb,
    input  wire                s_wlast,
    input  wire                s_wvalid,
    output wire                s_wready,
    output reg  [ID_WIDTH-1:0] s_bid,
    output reg  [1:0]          s_bresp,
    output reg                 s_bvalid,
    input  wire                s_bready,
    input  wire [ID_WIDTH-1:0] s_arid,
    input  wire [31:0]         s_araddr,
    input  wire [7:0]          s_arlen,
    input  wire [2:0]          s_arsize,
    input  wire [1:0]          s_arburst,
    input  wire [2:0]          s_arprot,
    input  wire                s_arvalid,
    output wire                s_arready,
    output reg  [ID_WIDTH-1:0] s_rid,
    output reg  [31:0]         s_rdata,
    output reg  [1:0]          s_rresp,
    output reg                 s_rlast,
    output reg                 s_rvalid,
    input  wire                s_rready,
    // AXI4-Lite master
    output reg  [31:0]         m_awaddr,
    output reg  [2:0]          m_awprot,
    output reg                 m_awvalid,
    input  wire                m_awready,
    output reg  [31:0]         m_wdata,
    output reg  [3:0]          m_wstrb,
    output reg                 m_wvalid,
    input  wire                m_wready,
    input  wire [1:0]          m_bresp,
    input  wire                m_bvalid,
    output wire                m_bready,
    output reg  [31:0]         m_araddr,
    output reg  [2:0]          m_arprot,
    output reg                 m_arvalid,
    input  wire                m_arready,
    input  wire [31:0]         m_rdata,
    input  wire [1:0]          m_rresp,
    input  wire                m_rvalid,
    output wire                m_rready
);

    localparam [1:0] BURST_FIXED = 2'b00;

    // Address of the beat after `addr`.
    function [31:0] next_addr;
        input [31:0] addr;
        input [2:0]  size;
        input [1:0]  burst;
        begin
            if (burst == BURST_FIXED)
                next_addr = addr;
            else
                next_addr = (addr & ~((32'd1 << size) - 32'd1)) + (32'd1 << size);
        end
    endfunction

    // Worse of two responses: DECERR (3) > SLVERR (2) > OKAY (0).
    function [1:0] worst;
        input [1:0] a;
        input [1:0] b;
        begin
            worst = (a == 2'b11 || b == 2'b11) ? 2'b11 :
                    (a == 2'b10 || b == 2'b10) ? 2'b10 : 2'b00;
        end
    endfunction

    // ------------------------------------------------------------------
    // Writes
    // ------------------------------------------------------------------
    localparam [1:0] W_IDLE = 2'd0, W_DATA = 2'd1, W_LITE = 2'd2;

    reg [1:0]  wr_st;
    reg [7:0]  wcnt;        // beats left after the current one
    reg [2:0]  wsize;
    reg [1:0]  wburst;

    assign s_awready = (wr_st == W_IDLE) && !s_bvalid;
    assign s_wready  = (wr_st == W_DATA);
    assign m_bready  = (wr_st == W_LITE) && !m_awvalid && !m_wvalid;

    wire unused_w = &{1'b0, s_wlast};

    always @(posedge clk) begin
        if (rst) begin
            wr_st       <= W_IDLE;
            wcnt      <= 8'd0;
            wsize     <= 3'd0;
            wburst    <= 2'd0;
            s_bid     <= {ID_WIDTH{1'b0}};
            s_bresp   <= 2'b00;
            s_bvalid  <= 1'b0;
            m_awaddr  <= 32'd0;
            m_awprot  <= 3'd0;
            m_awvalid <= 1'b0;
            m_wdata   <= 32'd0;
            m_wstrb   <= 4'd0;
            m_wvalid  <= 1'b0;
        end else begin
            if (s_bvalid && s_bready)
                s_bvalid <= 1'b0;
            if (m_awvalid && m_awready)
                m_awvalid <= 1'b0;
            if (m_wvalid && m_wready)
                m_wvalid <= 1'b0;
            case (wr_st)
                W_IDLE:
                    if (s_awvalid && s_awready) begin
                        s_bid    <= s_awid;
                        s_bresp  <= 2'b00;
                        m_awaddr <= s_awaddr;
                        m_awprot <= s_awprot;
                        wcnt     <= s_awlen;
                        wsize    <= s_awsize;
                        wburst   <= s_awburst;
                        wr_st      <= W_DATA;
                    end
                W_DATA:
                    if (s_wvalid) begin
                        m_wdata   <= s_wdata;
                        m_wstrb   <= s_wstrb;
                        m_awvalid <= 1'b1;
                        m_wvalid  <= 1'b1;
                        wr_st       <= W_LITE;
                    end
                W_LITE:
                    if (m_bvalid && m_bready) begin
                        s_bresp <= worst(s_bresp, m_bresp);
                        if (wcnt == 8'd0) begin
                            s_bvalid <= 1'b1;
                            wr_st      <= W_IDLE;
                        end else begin
                            wcnt     <= wcnt - 8'd1;
                            m_awaddr <= next_addr(m_awaddr, wsize, wburst);
                            wr_st      <= W_DATA;
                        end
                    end
                default:
                    wr_st <= W_IDLE;
            endcase
        end
    end

    // ------------------------------------------------------------------
    // Reads
    // ------------------------------------------------------------------
    localparam [1:0] R_IDLE = 2'd0, R_LITE = 2'd1, R_BEAT = 2'd2;

    reg [1:0] rd_st;
    reg [7:0] rcnt;
    reg [2:0] rsize;
    reg [1:0] rburst;

    assign s_arready = (rd_st == R_IDLE);
    assign m_rready  = (rd_st == R_LITE) && !m_arvalid;

    always @(posedge clk) begin
        if (rst) begin
            rd_st     <= R_IDLE;
            rcnt      <= 8'd0;
            rsize     <= 3'd0;
            rburst    <= 2'd0;
            s_rid     <= {ID_WIDTH{1'b0}};
            s_rdata   <= 32'd0;
            s_rresp   <= 2'b00;
            s_rlast   <= 1'b0;
            s_rvalid  <= 1'b0;
            m_araddr  <= 32'd0;
            m_arprot  <= 3'd0;
            m_arvalid <= 1'b0;
        end else begin
            if (m_arvalid && m_arready)
                m_arvalid <= 1'b0;
            case (rd_st)
                R_IDLE:
                    if (s_arvalid) begin
                        s_rid     <= s_arid;
                        m_araddr  <= s_araddr;
                        m_arprot  <= s_arprot;
                        rcnt      <= s_arlen;
                        rsize     <= s_arsize;
                        rburst    <= s_arburst;
                        m_arvalid <= 1'b1;
                        rd_st     <= R_LITE;
                    end
                R_LITE:
                    if (m_rvalid && m_rready) begin
                        s_rdata  <= m_rdata;
                        s_rresp  <= m_rresp;
                        s_rlast  <= (rcnt == 8'd0);
                        s_rvalid <= 1'b1;
                        rd_st    <= R_BEAT;
                    end
                R_BEAT:
                    if (s_rready) begin
                        s_rvalid <= 1'b0;
                        if (rcnt == 8'd0) begin
                            rd_st <= R_IDLE;
                        end else begin
                            rcnt      <= rcnt - 8'd1;
                            m_araddr  <= next_addr(m_araddr, rsize, rburst);
                            m_arvalid <= 1'b1;
                            rd_st     <= R_LITE;
                        end
                    end
                default:
                    rd_st <= R_IDLE;
            endcase
        end
    end

endmodule
