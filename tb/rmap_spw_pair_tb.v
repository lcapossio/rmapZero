/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Integration bench: two RMAP nodes over a real SpaceWire link.
 *
 * Side A and side B each pair an rmap_node_axil (PIO FIFOs) with a
 * spacewire_reloaded spw_axi_top (third_party/spacewire_reloaded, generic
 * RX/TX front ends). The SpaceWire data/strobe pairs are cross-connected and
 * the two sides run from independent clocks (A_CLOCK_HZ, B_CLOCK_HZ), so the
 * link is a genuinely asynchronous SpaceWire connection. Per side, x_csr_*
 * is the SpaceWire core's register slave, x_rcsr_* the RMAP node's register
 * slave and x_mem_* the target's AXI4-Lite master; everything RMAP is driven
 * through x_rcsr_*. Non-RMAP traffic and the external authorisation and
 * data-stream ports are not used here.
 */

`timescale 1ns / 1ps

module rmap_spw_pair_tb #(
    parameter integer A_CLOCK_HZ = 20000000,
    parameter integer B_CLOCK_HZ = 30000000
) (
    input  wire         a_clk,
    input  wire         a_rst,
    input  wire [7:0]  a_csr_awaddr,
    input  wire         a_csr_awvalid,
    output wire         a_csr_awready,
    input  wire [31:0] a_csr_wdata,
    input  wire [3:0]  a_csr_wstrb,
    input  wire         a_csr_wvalid,
    output wire         a_csr_wready,
    output wire [1:0]  a_csr_bresp,
    output wire         a_csr_bvalid,
    input  wire         a_csr_bready,
    input  wire [7:0]  a_csr_araddr,
    input  wire         a_csr_arvalid,
    output wire         a_csr_arready,
    output wire [31:0] a_csr_rdata,
    output wire [1:0]  a_csr_rresp,
    output wire         a_csr_rvalid,
    input  wire         a_csr_rready,
    output wire         a_spw_irq,
    input  wire [7:0]  a_rcsr_awaddr,
    input  wire         a_rcsr_awvalid,
    output wire         a_rcsr_awready,
    input  wire [31:0] a_rcsr_wdata,
    input  wire [3:0]  a_rcsr_wstrb,
    input  wire         a_rcsr_wvalid,
    output wire         a_rcsr_wready,
    output wire [1:0]  a_rcsr_bresp,
    output wire         a_rcsr_bvalid,
    input  wire         a_rcsr_bready,
    input  wire [7:0]  a_rcsr_araddr,
    input  wire         a_rcsr_arvalid,
    output wire         a_rcsr_arready,
    output wire [31:0] a_rcsr_rdata,
    output wire [1:0]  a_rcsr_rresp,
    output wire         a_rcsr_rvalid,
    input  wire         a_rcsr_rready,
    output wire         a_rmap_irq,
    output wire [31:0] a_mem_awaddr,
    output wire [2:0]  a_mem_awprot,
    output wire         a_mem_awvalid,
    input  wire         a_mem_awready,
    output wire [31:0] a_mem_wdata,
    output wire [3:0]  a_mem_wstrb,
    output wire         a_mem_wvalid,
    input  wire         a_mem_wready,
    input  wire [1:0]  a_mem_bresp,
    input  wire         a_mem_bvalid,
    output wire         a_mem_bready,
    output wire [31:0] a_mem_araddr,
    output wire [2:0]  a_mem_arprot,
    output wire         a_mem_arvalid,
    input  wire         a_mem_arready,
    input  wire [31:0] a_mem_rdata,
    input  wire [1:0]  a_mem_rresp,
    input  wire         a_mem_rvalid,
    output wire         a_mem_rready,
    input  wire         b_clk,
    input  wire         b_rst,
    input  wire [7:0]  b_csr_awaddr,
    input  wire         b_csr_awvalid,
    output wire         b_csr_awready,
    input  wire [31:0] b_csr_wdata,
    input  wire [3:0]  b_csr_wstrb,
    input  wire         b_csr_wvalid,
    output wire         b_csr_wready,
    output wire [1:0]  b_csr_bresp,
    output wire         b_csr_bvalid,
    input  wire         b_csr_bready,
    input  wire [7:0]  b_csr_araddr,
    input  wire         b_csr_arvalid,
    output wire         b_csr_arready,
    output wire [31:0] b_csr_rdata,
    output wire [1:0]  b_csr_rresp,
    output wire         b_csr_rvalid,
    input  wire         b_csr_rready,
    output wire         b_spw_irq,
    input  wire [7:0]  b_rcsr_awaddr,
    input  wire         b_rcsr_awvalid,
    output wire         b_rcsr_awready,
    input  wire [31:0] b_rcsr_wdata,
    input  wire [3:0]  b_rcsr_wstrb,
    input  wire         b_rcsr_wvalid,
    output wire         b_rcsr_wready,
    output wire [1:0]  b_rcsr_bresp,
    output wire         b_rcsr_bvalid,
    input  wire         b_rcsr_bready,
    input  wire [7:0]  b_rcsr_araddr,
    input  wire         b_rcsr_arvalid,
    output wire         b_rcsr_arready,
    output wire [31:0] b_rcsr_rdata,
    output wire [1:0]  b_rcsr_rresp,
    output wire         b_rcsr_rvalid,
    input  wire         b_rcsr_rready,
    output wire         b_rmap_irq,
    output wire [31:0] b_mem_awaddr,
    output wire [2:0]  b_mem_awprot,
    output wire         b_mem_awvalid,
    input  wire         b_mem_awready,
    output wire [31:0] b_mem_wdata,
    output wire [3:0]  b_mem_wstrb,
    output wire         b_mem_wvalid,
    input  wire         b_mem_wready,
    input  wire [1:0]  b_mem_bresp,
    input  wire         b_mem_bvalid,
    output wire         b_mem_bready,
    output wire [31:0] b_mem_araddr,
    output wire [2:0]  b_mem_arprot,
    output wire         b_mem_arvalid,
    input  wire         b_mem_arready,
    input  wire [31:0] b_mem_rdata,
    input  wire [1:0]  b_mem_rresp,
    input  wire         b_mem_rvalid,
    output wire         b_mem_rready
);

    wire a_do, a_so, b_do, b_so;

    // ------------------------------------------------------------------
    // Side A
    // ------------------------------------------------------------------
    wire [7:0]  a_tx_tdata, a_rx_tdata;
    wire        a_tx_tvalid, a_tx_tready, a_tx_tlast;
    wire        a_rx_tvalid, a_rx_tready, a_rx_tlast;
    wire [0:0]  a_tx_tuser, a_rx_tuser;

    spw_axi_top #(
        .SYS_CLOCK_HZ    (A_CLOCK_HZ),
        .TX_CLOCK_HZ     (A_CLOCK_HZ),
        .RXIMPL          (0),
        .TXIMPL          (0),
        .RXFIFOSIZE_BITS (6),
        .TXFIFOSIZE_BITS (6),
        .AXI_ADDR_WIDTH  (8)
    ) u_a_spw (
        .clk           (a_clk),
        .rxclk         (a_clk),
        .txclk         (a_clk),
        .rst           (a_rst),
        .s_axi_awaddr  (a_csr_awaddr),
        .s_axi_awvalid (a_csr_awvalid),
        .s_axi_awready (a_csr_awready),
        .s_axi_wdata   (a_csr_wdata),
        .s_axi_wstrb   (a_csr_wstrb),
        .s_axi_wvalid  (a_csr_wvalid),
        .s_axi_wready  (a_csr_wready),
        .s_axi_bresp   (a_csr_bresp),
        .s_axi_bvalid  (a_csr_bvalid),
        .s_axi_bready  (a_csr_bready),
        .s_axi_araddr  (a_csr_araddr),
        .s_axi_arvalid (a_csr_arvalid),
        .s_axi_arready (a_csr_arready),
        .s_axi_rdata   (a_csr_rdata),
        .s_axi_rresp   (a_csr_rresp),
        .s_axi_rvalid  (a_csr_rvalid),
        .s_axi_rready  (a_csr_rready),
        .s_axis_tdata  (a_tx_tdata),
        .s_axis_tvalid (a_tx_tvalid),
        .s_axis_tready (a_tx_tready),
        .s_axis_tlast  (a_tx_tlast),
        .s_axis_tuser  (a_tx_tuser),
        .m_axis_tdata  (a_rx_tdata),
        .m_axis_tvalid (a_rx_tvalid),
        .m_axis_tready (a_rx_tready),
        .m_axis_tlast  (a_rx_tlast),
        .m_axis_tuser  (a_rx_tuser),
        .irq           (a_spw_irq),
        .spw_di        (b_do),
        .spw_si        (b_so),
        .spw_do        (a_do),
        .spw_so        (a_so)
    );

    wire [7:0]  a_oth_tdata;
    wire        a_oth_tvalid, a_oth_tlast, a_oth_s_tready;
    wire [0:0]  a_oth_tuser;
    wire        a_auth_req;
    wire [7:0]  a_auth_instr, a_auth_ext_addr;
    wire [31:0] a_auth_addr;
    wire [23:0] a_auth_len;
    wire        a_s_wr_tready, a_m_rd_tvalid, a_m_rd_tlast;
    wire [7:0]  a_m_rd_tdata;

    rmap_node_axil #(
        .ADDR_WIDTH     (32),
        .VERIFY_BYTES   (8),
        .MAX_PATH       (8),
        .PIO_ENABLE     (1),
        .PIO_DEPTH_LOG2 (6)
    ) u_a_node (
        .clk            (a_clk),
        .rst            (a_rst),
        .s_axil_awaddr  (a_rcsr_awaddr),
        .s_axil_awvalid (a_rcsr_awvalid),
        .s_axil_awready (a_rcsr_awready),
        .s_axil_wdata   (a_rcsr_wdata),
        .s_axil_wstrb   (a_rcsr_wstrb),
        .s_axil_wvalid  (a_rcsr_wvalid),
        .s_axil_wready  (a_rcsr_wready),
        .s_axil_bresp   (a_rcsr_bresp),
        .s_axil_bvalid  (a_rcsr_bvalid),
        .s_axil_bready  (a_rcsr_bready),
        .s_axil_araddr  (a_rcsr_araddr),
        .s_axil_arvalid (a_rcsr_arvalid),
        .s_axil_arready (a_rcsr_arready),
        .s_axil_rdata   (a_rcsr_rdata),
        .s_axil_rresp   (a_rcsr_rresp),
        .s_axil_rvalid  (a_rcsr_rvalid),
        .s_axil_rready  (a_rcsr_rready),
        .irq            (a_rmap_irq),
        .s_axis_tdata   (a_rx_tdata),
        .s_axis_tvalid  (a_rx_tvalid),
        .s_axis_tready  (a_rx_tready),
        .s_axis_tlast   (a_rx_tlast),
        .s_axis_tuser   (a_rx_tuser),
        .m_axis_tdata   (a_tx_tdata),
        .m_axis_tvalid  (a_tx_tvalid),
        .m_axis_tready  (a_tx_tready),
        .m_axis_tlast   (a_tx_tlast),
        .m_axis_tuser   (a_tx_tuser),
        .m_oth_tdata    (a_oth_tdata),
        .m_oth_tvalid   (a_oth_tvalid),
        .m_oth_tready   (1'b1),
        .m_oth_tlast    (a_oth_tlast),
        .m_oth_tuser    (a_oth_tuser),
        .s_oth_tdata    (8'h00),
        .s_oth_tvalid   (1'b0),
        .s_oth_tready   (a_oth_s_tready),
        .s_oth_tlast    (1'b0),
        .s_oth_tuser    (1'b0),
        .auth_req       (a_auth_req),
        .auth_instr     (a_auth_instr),
        .auth_ext_addr  (a_auth_ext_addr),
        .auth_addr      (a_auth_addr),
        .auth_len       (a_auth_len),
        .auth_ack       (1'b0),
        .auth_ok        (1'b0),
        .m_axi_awaddr   (a_mem_awaddr),
        .m_axi_awprot   (a_mem_awprot),
        .m_axi_awvalid  (a_mem_awvalid),
        .m_axi_awready  (a_mem_awready),
        .m_axi_wdata    (a_mem_wdata),
        .m_axi_wstrb    (a_mem_wstrb),
        .m_axi_wvalid   (a_mem_wvalid),
        .m_axi_wready   (a_mem_wready),
        .m_axi_bresp    (a_mem_bresp),
        .m_axi_bvalid   (a_mem_bvalid),
        .m_axi_bready   (a_mem_bready),
        .m_axi_araddr   (a_mem_araddr),
        .m_axi_arprot   (a_mem_arprot),
        .m_axi_arvalid  (a_mem_arvalid),
        .m_axi_arready  (a_mem_arready),
        .m_axi_rdata    (a_mem_rdata),
        .m_axi_rresp    (a_mem_rresp),
        .m_axi_rvalid   (a_mem_rvalid),
        .m_axi_rready   (a_mem_rready),
        .s_wr_tdata     (8'h00),
        .s_wr_tvalid    (1'b0),
        .s_wr_tready    (a_s_wr_tready),
        .m_rd_tdata     (a_m_rd_tdata),
        .m_rd_tvalid    (a_m_rd_tvalid),
        .m_rd_tready    (1'b0),
        .m_rd_tlast     (a_m_rd_tlast)
    );

    // ------------------------------------------------------------------
    // Side B
    // ------------------------------------------------------------------
    wire [7:0]  b_tx_tdata, b_rx_tdata;
    wire        b_tx_tvalid, b_tx_tready, b_tx_tlast;
    wire        b_rx_tvalid, b_rx_tready, b_rx_tlast;
    wire [0:0]  b_tx_tuser, b_rx_tuser;

    spw_axi_top #(
        .SYS_CLOCK_HZ    (B_CLOCK_HZ),
        .TX_CLOCK_HZ     (B_CLOCK_HZ),
        .RXIMPL          (0),
        .TXIMPL          (0),
        .RXFIFOSIZE_BITS (6),
        .TXFIFOSIZE_BITS (6),
        .AXI_ADDR_WIDTH  (8)
    ) u_b_spw (
        .clk           (b_clk),
        .rxclk         (b_clk),
        .txclk         (b_clk),
        .rst           (b_rst),
        .s_axi_awaddr  (b_csr_awaddr),
        .s_axi_awvalid (b_csr_awvalid),
        .s_axi_awready (b_csr_awready),
        .s_axi_wdata   (b_csr_wdata),
        .s_axi_wstrb   (b_csr_wstrb),
        .s_axi_wvalid  (b_csr_wvalid),
        .s_axi_wready  (b_csr_wready),
        .s_axi_bresp   (b_csr_bresp),
        .s_axi_bvalid  (b_csr_bvalid),
        .s_axi_bready  (b_csr_bready),
        .s_axi_araddr  (b_csr_araddr),
        .s_axi_arvalid (b_csr_arvalid),
        .s_axi_arready (b_csr_arready),
        .s_axi_rdata   (b_csr_rdata),
        .s_axi_rresp   (b_csr_rresp),
        .s_axi_rvalid  (b_csr_rvalid),
        .s_axi_rready  (b_csr_rready),
        .s_axis_tdata  (b_tx_tdata),
        .s_axis_tvalid (b_tx_tvalid),
        .s_axis_tready (b_tx_tready),
        .s_axis_tlast  (b_tx_tlast),
        .s_axis_tuser  (b_tx_tuser),
        .m_axis_tdata  (b_rx_tdata),
        .m_axis_tvalid (b_rx_tvalid),
        .m_axis_tready (b_rx_tready),
        .m_axis_tlast  (b_rx_tlast),
        .m_axis_tuser  (b_rx_tuser),
        .irq           (b_spw_irq),
        .spw_di        (a_do),
        .spw_si        (a_so),
        .spw_do        (b_do),
        .spw_so        (b_so)
    );

    wire [7:0]  b_oth_tdata;
    wire        b_oth_tvalid, b_oth_tlast, b_oth_s_tready;
    wire [0:0]  b_oth_tuser;
    wire        b_auth_req;
    wire [7:0]  b_auth_instr, b_auth_ext_addr;
    wire [31:0] b_auth_addr;
    wire [23:0] b_auth_len;
    wire        b_s_wr_tready, b_m_rd_tvalid, b_m_rd_tlast;
    wire [7:0]  b_m_rd_tdata;

    rmap_node_axil #(
        .ADDR_WIDTH     (32),
        .VERIFY_BYTES   (8),
        .MAX_PATH       (8),
        .PIO_ENABLE     (1),
        .PIO_DEPTH_LOG2 (6)
    ) u_b_node (
        .clk            (b_clk),
        .rst            (b_rst),
        .s_axil_awaddr  (b_rcsr_awaddr),
        .s_axil_awvalid (b_rcsr_awvalid),
        .s_axil_awready (b_rcsr_awready),
        .s_axil_wdata   (b_rcsr_wdata),
        .s_axil_wstrb   (b_rcsr_wstrb),
        .s_axil_wvalid  (b_rcsr_wvalid),
        .s_axil_wready  (b_rcsr_wready),
        .s_axil_bresp   (b_rcsr_bresp),
        .s_axil_bvalid  (b_rcsr_bvalid),
        .s_axil_bready  (b_rcsr_bready),
        .s_axil_araddr  (b_rcsr_araddr),
        .s_axil_arvalid (b_rcsr_arvalid),
        .s_axil_arready (b_rcsr_arready),
        .s_axil_rdata   (b_rcsr_rdata),
        .s_axil_rresp   (b_rcsr_rresp),
        .s_axil_rvalid  (b_rcsr_rvalid),
        .s_axil_rready  (b_rcsr_rready),
        .irq            (b_rmap_irq),
        .s_axis_tdata   (b_rx_tdata),
        .s_axis_tvalid  (b_rx_tvalid),
        .s_axis_tready  (b_rx_tready),
        .s_axis_tlast   (b_rx_tlast),
        .s_axis_tuser   (b_rx_tuser),
        .m_axis_tdata   (b_tx_tdata),
        .m_axis_tvalid  (b_tx_tvalid),
        .m_axis_tready  (b_tx_tready),
        .m_axis_tlast   (b_tx_tlast),
        .m_axis_tuser   (b_tx_tuser),
        .m_oth_tdata    (b_oth_tdata),
        .m_oth_tvalid   (b_oth_tvalid),
        .m_oth_tready   (1'b1),
        .m_oth_tlast    (b_oth_tlast),
        .m_oth_tuser    (b_oth_tuser),
        .s_oth_tdata    (8'h00),
        .s_oth_tvalid   (1'b0),
        .s_oth_tready   (b_oth_s_tready),
        .s_oth_tlast    (1'b0),
        .s_oth_tuser    (1'b0),
        .auth_req       (b_auth_req),
        .auth_instr     (b_auth_instr),
        .auth_ext_addr  (b_auth_ext_addr),
        .auth_addr      (b_auth_addr),
        .auth_len       (b_auth_len),
        .auth_ack       (1'b0),
        .auth_ok        (1'b0),
        .m_axi_awaddr   (b_mem_awaddr),
        .m_axi_awprot   (b_mem_awprot),
        .m_axi_awvalid  (b_mem_awvalid),
        .m_axi_awready  (b_mem_awready),
        .m_axi_wdata    (b_mem_wdata),
        .m_axi_wstrb    (b_mem_wstrb),
        .m_axi_wvalid   (b_mem_wvalid),
        .m_axi_wready   (b_mem_wready),
        .m_axi_bresp    (b_mem_bresp),
        .m_axi_bvalid   (b_mem_bvalid),
        .m_axi_bready   (b_mem_bready),
        .m_axi_araddr   (b_mem_araddr),
        .m_axi_arprot   (b_mem_arprot),
        .m_axi_arvalid  (b_mem_arvalid),
        .m_axi_arready  (b_mem_arready),
        .m_axi_rdata    (b_mem_rdata),
        .m_axi_rresp    (b_mem_rresp),
        .m_axi_rvalid   (b_mem_rvalid),
        .m_axi_rready   (b_mem_rready),
        .s_wr_tdata     (8'h00),
        .s_wr_tvalid    (1'b0),
        .s_wr_tready    (b_s_wr_tready),
        .m_rd_tdata     (b_m_rd_tdata),
        .m_rd_tvalid    (b_m_rd_tvalid),
        .m_rd_tready    (1'b0),
        .m_rd_tlast     (b_m_rd_tlast)
    );

endmodule
