/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Single-outstanding AXI4-Lite master for the RMAP target.
 *
 * The target issues one 32-bit word access at a time through a simple
 * request/acknowledge port:
 *   - hold req high with we/addr/wdata/wstrb stable until ack;
 *   - ack is a one-cycle pulse; rdata (reads) and err (any non-OKAY
 *     response) are valid in the ack cycle.
 * addr is a 32-bit word address (byte address bits [ADDR_WIDTH-1:2]);
 * byte selection is done with wstrb (writes) or by the caller (reads).
 * Any response other than OKAY (SLVERR, DECERR, and EXOKAY, which
 * AXI4-Lite does not define) is reported as err.
 *
 * AW and W are presented together and may be accepted in either order.
 * BREADY/RREADY are only asserted while a response is expected. All AXI
 * outputs are registered.
 */

`timescale 1ns / 1ps

module rmap_axil_master #(
    parameter integer ADDR_WIDTH = 32
) (
    input  wire                  clk,
    input  wire                  rst,

    input  wire                  req,
    input  wire                  we,
    input  wire [ADDR_WIDTH-1:2] addr,
    input  wire [31:0]           wdata,
    input  wire [3:0]            wstrb,
    output reg                   ack,
    output reg  [31:0]           rdata,
    output reg                   err,

    output reg  [ADDR_WIDTH-1:0] m_axi_awaddr,
    output wire [2:0]            m_axi_awprot,
    output reg                   m_axi_awvalid,
    input  wire                  m_axi_awready,
    output reg  [31:0]           m_axi_wdata,
    output reg  [3:0]            m_axi_wstrb,
    output reg                   m_axi_wvalid,
    input  wire                  m_axi_wready,
    input  wire [1:0]            m_axi_bresp,
    input  wire                  m_axi_bvalid,
    output reg                   m_axi_bready,
    output reg  [ADDR_WIDTH-1:0] m_axi_araddr,
    output wire [2:0]            m_axi_arprot,
    output reg                   m_axi_arvalid,
    input  wire                  m_axi_arready,
    input  wire [31:0]           m_axi_rdata,
    input  wire [1:0]            m_axi_rresp,
    input  wire                  m_axi_rvalid,
    output reg                   m_axi_rready
);

    localparam [1:0] S_IDLE  = 2'd0;
    localparam [1:0] S_WRITE = 2'd1;
    localparam [1:0] S_READ  = 2'd2;

    reg [1:0] state;

    // Unprivileged, secure, data access.
    assign m_axi_awprot = 3'b000;
    assign m_axi_arprot = 3'b000;

    wire [ADDR_WIDTH-1:0] word_addr = {addr, 2'b00};

    always @(posedge clk) begin
        ack <= 1'b0;
        if (rst) begin
            state         <= S_IDLE;
            err           <= 1'b0;
            rdata         <= 32'd0;
            m_axi_awaddr  <= {ADDR_WIDTH{1'b0}};
            m_axi_awvalid <= 1'b0;
            m_axi_wdata   <= 32'd0;
            m_axi_wstrb   <= 4'd0;
            m_axi_wvalid  <= 1'b0;
            m_axi_bready  <= 1'b0;
            m_axi_araddr  <= {ADDR_WIDTH{1'b0}};
            m_axi_arvalid <= 1'b0;
            m_axi_rready  <= 1'b0;
        end else begin
            case (state)
                S_IDLE: begin
                    // ack is registered, so req is still high in the cycle
                    // ack pulses; do not start a second access then.
                    if (req && !ack) begin
                        if (we) begin
                            m_axi_awaddr  <= word_addr;
                            m_axi_awvalid <= 1'b1;
                            m_axi_wdata   <= wdata;
                            m_axi_wstrb   <= wstrb;
                            m_axi_wvalid  <= 1'b1;
                            m_axi_bready  <= 1'b1;
                            state         <= S_WRITE;
                        end else begin
                            m_axi_araddr  <= word_addr;
                            m_axi_arvalid <= 1'b1;
                            m_axi_rready  <= 1'b1;
                            state         <= S_READ;
                        end
                    end
                end

                S_WRITE: begin
                    if (m_axi_awready)
                        m_axi_awvalid <= 1'b0;
                    if (m_axi_wready)
                        m_axi_wvalid <= 1'b0;
                    // A slave may only respond after both AW and W have
                    // been accepted, so B completes the access.
                    if (m_axi_bvalid) begin
                        m_axi_bready <= 1'b0;
                        err          <= |m_axi_bresp;
                        ack          <= 1'b1;
                        state        <= S_IDLE;
                    end
                end

                S_READ: begin
                    if (m_axi_arready)
                        m_axi_arvalid <= 1'b0;
                    if (m_axi_rvalid) begin
                        m_axi_rready <= 1'b0;
                        rdata        <= m_axi_rdata;
                        err          <= |m_axi_rresp;
                        ack          <= 1'b1;
                        state        <= S_IDLE;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end

endmodule
