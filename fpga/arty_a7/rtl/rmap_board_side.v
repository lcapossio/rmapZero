/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * One SpaceWire RMAP node of the board system: a spacewire_reloaded
 * spw_axi_top (generic RX/TX front ends, one clock) feeding, with DMA = 0,
 * an rmap_node_axil with PIO FIFOs (the configuration tb/rmap_spw_pair_tb.v
 * runs in simulation) or, with DMA = 1, an rmap_node_axil_dma. csr_* is the
 * SpaceWire core's register slave, rcsr_* the RMAP node's register slave and
 * mem_* the RMAP target's memory master: AXI4-Lite with DMA = 1; with DMA = 0
 * the target uses 16-word AXI4 bursts, split here into AXI4-Lite beats, so
 * that the board runs both modes. dcsr_* is the DMA's register
 * slave and dmem_* its memory master, whose AXI4 bursts are split into
 * AXI4-Lite beats for the board crossbar; without DMA both are idle. Non-RMAP traffic is discarded, nothing is sent on the
 * non-RMAP path, and the external authorisation and data-stream ports are
 * not used.
 */

`timescale 1ns / 1ps

module rmap_board_side #(
    parameter integer CLOCK_HZ = 100000000,
    parameter integer DMA      = 0
) (
    input  wire        clk,
    input  wire        rst,
    input  wire [7:0]  csr_awaddr,
    input  wire        csr_awvalid,
    output wire        csr_awready,
    input  wire [31:0] csr_wdata,
    input  wire [3:0]  csr_wstrb,
    input  wire        csr_wvalid,
    output wire        csr_wready,
    output wire [1:0]  csr_bresp,
    output wire        csr_bvalid,
    input  wire        csr_bready,
    input  wire [7:0]  csr_araddr,
    input  wire        csr_arvalid,
    output wire        csr_arready,
    output wire [31:0] csr_rdata,
    output wire [1:0]  csr_rresp,
    output wire        csr_rvalid,
    input  wire        csr_rready,
    input  wire [7:0]  rcsr_awaddr,
    input  wire        rcsr_awvalid,
    output wire        rcsr_awready,
    input  wire [31:0] rcsr_wdata,
    input  wire [3:0]  rcsr_wstrb,
    input  wire        rcsr_wvalid,
    output wire        rcsr_wready,
    output wire [1:0]  rcsr_bresp,
    output wire        rcsr_bvalid,
    input  wire        rcsr_bready,
    input  wire [7:0]  rcsr_araddr,
    input  wire        rcsr_arvalid,
    output wire        rcsr_arready,
    output wire [31:0] rcsr_rdata,
    output wire [1:0]  rcsr_rresp,
    output wire        rcsr_rvalid,
    input  wire        rcsr_rready,
    output wire [31:0] mem_awaddr,
    output wire [2:0]  mem_awprot,
    output wire        mem_awvalid,
    input  wire        mem_awready,
    output wire [31:0] mem_wdata,
    output wire [3:0]  mem_wstrb,
    output wire        mem_wvalid,
    input  wire        mem_wready,
    input  wire [1:0]  mem_bresp,
    input  wire        mem_bvalid,
    output wire        mem_bready,
    output wire [31:0] mem_araddr,
    output wire [2:0]  mem_arprot,
    output wire        mem_arvalid,
    input  wire        mem_arready,
    input  wire [31:0] mem_rdata,
    input  wire [1:0]  mem_rresp,
    input  wire        mem_rvalid,
    output wire        mem_rready,
    input  wire [15:0] dcsr_awaddr,
    input  wire        dcsr_awvalid,
    output wire        dcsr_awready,
    input  wire [31:0] dcsr_wdata,
    input  wire [3:0]  dcsr_wstrb,
    input  wire        dcsr_wvalid,
    output wire        dcsr_wready,
    output wire [1:0]  dcsr_bresp,
    output wire        dcsr_bvalid,
    input  wire        dcsr_bready,
    input  wire [15:0] dcsr_araddr,
    input  wire        dcsr_arvalid,
    output wire        dcsr_arready,
    output wire [31:0] dcsr_rdata,
    output wire [1:0]  dcsr_rresp,
    output wire        dcsr_rvalid,
    input  wire        dcsr_rready,
    output wire [31:0] dmem_awaddr,
    output wire [2:0]  dmem_awprot,
    output wire        dmem_awvalid,
    input  wire        dmem_awready,
    output wire [31:0] dmem_wdata,
    output wire [3:0]  dmem_wstrb,
    output wire        dmem_wvalid,
    input  wire        dmem_wready,
    input  wire [1:0]  dmem_bresp,
    input  wire        dmem_bvalid,
    output wire        dmem_bready,
    output wire [31:0] dmem_araddr,
    output wire [2:0]  dmem_arprot,
    output wire        dmem_arvalid,
    input  wire        dmem_arready,
    input  wire [31:0] dmem_rdata,
    input  wire [1:0]  dmem_rresp,
    input  wire        dmem_rvalid,
    output wire        dmem_rready,
    output wire        spw_irq,
    output wire        rmap_irq,
    input  wire        spw_di,
    input  wire        spw_si,
    output wire        spw_do,
    output wire        spw_so
);

    wire [7:0] tx_tdata, rx_tdata;
    wire       tx_tvalid, tx_tready, tx_tlast;
    wire       rx_tvalid, rx_tready, rx_tlast;
    wire [0:0] tx_tuser, rx_tuser;

    spw_axi_top #(
        .SYS_CLOCK_HZ    (CLOCK_HZ),
        .TX_CLOCK_HZ     (CLOCK_HZ),
        .RXIMPL          (0),
        .TXIMPL          (0),
        .RXFIFOSIZE_BITS (6),
        .TXFIFOSIZE_BITS (6),
        .AXI_ADDR_WIDTH  (8)
    ) u_spw (
        .clk           (clk),
        .rxclk         (clk),
        .txclk         (clk),
        .rst           (rst),
        .s_axi_awaddr  (csr_awaddr),
        .s_axi_awvalid (csr_awvalid),
        .s_axi_awready (csr_awready),
        .s_axi_wdata   (csr_wdata),
        .s_axi_wstrb   (csr_wstrb),
        .s_axi_wvalid  (csr_wvalid),
        .s_axi_wready  (csr_wready),
        .s_axi_bresp   (csr_bresp),
        .s_axi_bvalid  (csr_bvalid),
        .s_axi_bready  (csr_bready),
        .s_axi_araddr  (csr_araddr),
        .s_axi_arvalid (csr_arvalid),
        .s_axi_arready (csr_arready),
        .s_axi_rdata   (csr_rdata),
        .s_axi_rresp   (csr_rresp),
        .s_axi_rvalid  (csr_rvalid),
        .s_axi_rready  (csr_rready),
        .s_axis_tdata  (tx_tdata),
        .s_axis_tvalid (tx_tvalid),
        .s_axis_tready (tx_tready),
        .s_axis_tlast  (tx_tlast),
        .s_axis_tuser  (tx_tuser),
        .m_axis_tdata  (rx_tdata),
        .m_axis_tvalid (rx_tvalid),
        .m_axis_tready (rx_tready),
        .m_axis_tlast  (rx_tlast),
        .m_axis_tuser  (rx_tuser),
        .irq           (spw_irq),
        .spw_di        (spw_di),
        .spw_si        (spw_si),
        .spw_do        (spw_do),
        .spw_so        (spw_so)
    );

    wire [7:0]  oth_tdata;
    wire        oth_tvalid, oth_tlast, oth_s_tready;
    wire [0:0]  oth_tuser;
    wire        auth_req;
    wire [7:0]  auth_instr, auth_ext_addr;
    wire [31:0] auth_addr;
    wire [23:0] auth_len;

    generate
    if (DMA != 0) begin : g_dma
        wire [31:0] d_awaddr, d_araddr, d_wdata, d_rdata;
        wire [7:0]  d_awlen, d_arlen;
        wire [2:0]  d_awsize, d_arsize, d_awprot, d_arprot;
        wire [1:0]  d_awburst, d_arburst, d_bresp, d_rresp;
        wire [3:0]  d_wstrb;
        wire        d_awvalid, d_awready, d_wlast, d_wvalid, d_wready, d_bvalid, d_bready;
        wire        d_arvalid, d_arready, d_rlast, d_rvalid, d_rready;
        wire [0:0]  d_bid, d_rid;
        wire        d_awlock, d_arlock, dma_irq;
        wire [3:0]  d_awcache, d_arcache, d_awqos, d_arqos;

        rmap_node_axil_dma #(
            .ADDR_WIDTH     (32),
            .VERIFY_BYTES   (8),
            .MAX_PATH       (8),
            .DMA_MAX_LEN    (4096),
            .DMA_MAX_BURST  (16),
            .CLK_HZ         (CLOCK_HZ)
        ) u_node (
            .clk            (clk),
            .rst            (rst),
            .s_axil_awaddr  (rcsr_awaddr),
            .s_axil_awvalid (rcsr_awvalid),
            .s_axil_awready (rcsr_awready),
            .s_axil_wdata   (rcsr_wdata),
            .s_axil_wstrb   (rcsr_wstrb),
            .s_axil_wvalid  (rcsr_wvalid),
            .s_axil_wready  (rcsr_wready),
            .s_axil_bresp   (rcsr_bresp),
            .s_axil_bvalid  (rcsr_bvalid),
            .s_axil_bready  (rcsr_bready),
            .s_axil_araddr  (rcsr_araddr),
            .s_axil_arvalid (rcsr_arvalid),
            .s_axil_arready (rcsr_arready),
            .s_axil_rdata   (rcsr_rdata),
            .s_axil_rresp   (rcsr_rresp),
            .s_axil_rvalid  (rcsr_rvalid),
            .s_axil_rready  (rcsr_rready),
            .irq            (rmap_irq),
            .s_axis_tdata   (rx_tdata),
            .s_axis_tvalid  (rx_tvalid),
            .s_axis_tready  (rx_tready),
            .s_axis_tlast   (rx_tlast),
            .s_axis_tuser   (rx_tuser),
            .m_axis_tdata   (tx_tdata),
            .m_axis_tvalid  (tx_tvalid),
            .m_axis_tready  (tx_tready),
            .m_axis_tlast   (tx_tlast),
            .m_axis_tuser   (tx_tuser),
            .m_oth_tdata    (oth_tdata),
            .m_oth_tvalid   (oth_tvalid),
            .m_oth_tready   (1'b1),
            .m_oth_tlast    (oth_tlast),
            .m_oth_tuser    (oth_tuser),
            .s_oth_tdata    (8'h00),
            .s_oth_tvalid   (1'b0),
            .s_oth_tready   (oth_s_tready),
            .s_oth_tlast    (1'b0),
            .s_oth_tuser    (1'b0),
            .auth_req       (auth_req),
            .auth_instr     (auth_instr),
            .auth_ext_addr  (auth_ext_addr),
            .auth_addr      (auth_addr),
            .auth_len       (auth_len),
            .auth_ack       (1'b0),
            .auth_ok        (1'b0),
            .m_axi_awaddr   (mem_awaddr),
            .m_axi_awprot   (mem_awprot),
            .m_axi_awvalid  (mem_awvalid),
            .m_axi_awready  (mem_awready),
            .m_axi_wdata    (mem_wdata),
            .m_axi_wstrb    (mem_wstrb),
            .m_axi_wvalid   (mem_wvalid),
            .m_axi_wready   (mem_wready),
            .m_axi_bresp    (mem_bresp),
            .m_axi_bvalid   (mem_bvalid),
            .m_axi_bready   (mem_bready),
            .m_axi_araddr   (mem_araddr),
            .m_axi_arprot   (mem_arprot),
            .m_axi_arvalid  (mem_arvalid),
            .m_axi_arready  (mem_arready),
            .m_axi_rdata    (mem_rdata),
            .m_axi_rresp    (mem_rresp),
            .m_axi_rvalid   (mem_rvalid),
            .m_axi_rready   (mem_rready),
            .s_dma_awaddr   (dcsr_awaddr),
            .s_dma_awvalid  (dcsr_awvalid),
            .s_dma_awready  (dcsr_awready),
            .s_dma_wdata    (dcsr_wdata),
            .s_dma_wstrb    (dcsr_wstrb),
            .s_dma_wvalid   (dcsr_wvalid),
            .s_dma_wready   (dcsr_wready),
            .s_dma_bresp    (dcsr_bresp),
            .s_dma_bvalid   (dcsr_bvalid),
            .s_dma_bready   (dcsr_bready),
            .s_dma_araddr   (dcsr_araddr),
            .s_dma_arvalid  (dcsr_arvalid),
            .s_dma_arready  (dcsr_arready),
            .s_dma_rdata    (dcsr_rdata),
            .s_dma_rresp    (dcsr_rresp),
            .s_dma_rvalid   (dcsr_rvalid),
            .s_dma_rready   (dcsr_rready),
            .dma_irq        (dma_irq),
            .m_dma_awaddr   (d_awaddr),
            .m_dma_awlen    (d_awlen),
            .m_dma_awsize   (d_awsize),
            .m_dma_awburst  (d_awburst),
            .m_dma_awprot   (d_awprot),
            .m_dma_awvalid  (d_awvalid),
            .m_dma_awready  (d_awready),
            .m_dma_wdata    (d_wdata),
            .m_dma_wstrb    (d_wstrb),
            .m_dma_wlast    (d_wlast),
            .m_dma_wvalid   (d_wvalid),
            .m_dma_wready   (d_wready),
            .m_dma_bresp    (d_bresp),
            .m_dma_bvalid   (d_bvalid),
            .m_dma_bready   (d_bready),
            .m_dma_araddr   (d_araddr),
            .m_dma_arlen    (d_arlen),
            .m_dma_arsize   (d_arsize),
            .m_dma_arburst  (d_arburst),
            .m_dma_arprot   (d_arprot),
            .m_dma_arvalid  (d_arvalid),
            .m_dma_arready  (d_arready),
            .m_dma_rdata    (d_rdata),
            .m_dma_rresp    (d_rresp),
            .m_dma_rlast    (d_rlast),
            .m_dma_rvalid   (d_rvalid),
            .m_dma_rready   (d_rready),
            .m_dma_awlock   (d_awlock),
            .m_dma_awcache  (d_awcache),
            .m_dma_awqos    (d_awqos),
            .m_dma_arlock   (d_arlock),
            .m_dma_arcache  (d_arcache),
            .m_dma_arqos    (d_arqos)
        );

        rmap_board_axi2lite #(
            .ID_WIDTH (1)
        ) u_dma_bridge (
            .clk            (clk),
            .rst            (rst),
            .s_awid         (1'b0),
            .s_arid         (1'b0),
            .s_bid          (d_bid),
            .s_rid          (d_rid),
            .s_awaddr       (d_awaddr),
            .s_awlen        (d_awlen),
            .s_awsize       (d_awsize),
            .s_awburst      (d_awburst),
            .s_awprot       (d_awprot),
            .s_awvalid      (d_awvalid),
            .s_awready      (d_awready),
            .s_wdata        (d_wdata),
            .s_wstrb        (d_wstrb),
            .s_wlast        (d_wlast),
            .s_wvalid       (d_wvalid),
            .s_wready       (d_wready),
            .s_bresp        (d_bresp),
            .s_bvalid       (d_bvalid),
            .s_bready       (d_bready),
            .s_araddr       (d_araddr),
            .s_arlen        (d_arlen),
            .s_arsize       (d_arsize),
            .s_arburst      (d_arburst),
            .s_arprot       (d_arprot),
            .s_arvalid      (d_arvalid),
            .s_arready      (d_arready),
            .s_rdata        (d_rdata),
            .s_rresp        (d_rresp),
            .s_rlast        (d_rlast),
            .s_rvalid       (d_rvalid),
            .s_rready       (d_rready),
            .m_awaddr       (dmem_awaddr),
            .m_awprot       (dmem_awprot),
            .m_awvalid      (dmem_awvalid),
            .m_awready      (dmem_awready),
            .m_wdata        (dmem_wdata),
            .m_wstrb        (dmem_wstrb),
            .m_wvalid       (dmem_wvalid),
            .m_wready       (dmem_wready),
            .m_bresp        (dmem_bresp),
            .m_bvalid       (dmem_bvalid),
            .m_bready       (dmem_bready),
            .m_araddr       (dmem_araddr),
            .m_arprot       (dmem_arprot),
            .m_arvalid      (dmem_arvalid),
            .m_arready      (dmem_arready),
            .m_rdata        (dmem_rdata),
            .m_rresp        (dmem_rresp),
            .m_rvalid       (dmem_rvalid),
            .m_rready       (dmem_rready)
        );
    end else begin : g_pio
        wire        s_wr_tready, m_rd_tvalid, m_rd_tlast;
        wire [7:0]  m_rd_tdata;

        // Target memory port: AXI4 bursts, split for the crossbar below.
        wire [31:0] t_awaddr, t_araddr, t_wdata, t_rdata;
        wire [7:0]  t_awlen, t_arlen;
        wire [2:0]  t_awsize, t_arsize, t_awprot, t_arprot;
        wire [1:0]  t_awburst, t_arburst, t_bresp, t_rresp;
        wire [3:0]  t_wstrb;
        wire        t_awvalid, t_awready, t_wlast, t_wvalid, t_wready, t_bvalid, t_bready;
        wire        t_arvalid, t_arready, t_rlast, t_rvalid, t_rready;
        wire [0:0]  t_bid, t_rid;

        rmap_node_axil #(
            .ADDR_WIDTH     (32),
            .VERIFY_BYTES   (8),
            .MEM_BURST      (16),
            .MAX_PATH       (8),
            .PIO_ENABLE     (1),
            .PIO_DEPTH_LOG2 (6)
        ) u_node (
            .clk            (clk),
            .rst            (rst),
            .s_axil_awaddr  (rcsr_awaddr),
            .s_axil_awvalid (rcsr_awvalid),
            .s_axil_awready (rcsr_awready),
            .s_axil_wdata   (rcsr_wdata),
            .s_axil_wstrb   (rcsr_wstrb),
            .s_axil_wvalid  (rcsr_wvalid),
            .s_axil_wready  (rcsr_wready),
            .s_axil_bresp   (rcsr_bresp),
            .s_axil_bvalid  (rcsr_bvalid),
            .s_axil_bready  (rcsr_bready),
            .s_axil_araddr  (rcsr_araddr),
            .s_axil_arvalid (rcsr_arvalid),
            .s_axil_arready (rcsr_arready),
            .s_axil_rdata   (rcsr_rdata),
            .s_axil_rresp   (rcsr_rresp),
            .s_axil_rvalid  (rcsr_rvalid),
            .s_axil_rready  (rcsr_rready),
            .irq            (rmap_irq),
            .s_axis_tdata   (rx_tdata),
            .s_axis_tvalid  (rx_tvalid),
            .s_axis_tready  (rx_tready),
            .s_axis_tlast   (rx_tlast),
            .s_axis_tuser   (rx_tuser),
            .m_axis_tdata   (tx_tdata),
            .m_axis_tvalid  (tx_tvalid),
            .m_axis_tready  (tx_tready),
            .m_axis_tlast   (tx_tlast),
            .m_axis_tuser   (tx_tuser),
            .m_oth_tdata    (oth_tdata),
            .m_oth_tvalid   (oth_tvalid),
            .m_oth_tready   (1'b1),
            .m_oth_tlast    (oth_tlast),
            .m_oth_tuser    (oth_tuser),
            .s_oth_tdata    (8'h00),
            .s_oth_tvalid   (1'b0),
            .s_oth_tready   (oth_s_tready),
            .s_oth_tlast    (1'b0),
            .s_oth_tuser    (1'b0),
            .auth_req       (auth_req),
            .auth_instr     (auth_instr),
            .auth_ext_addr  (auth_ext_addr),
            .auth_addr      (auth_addr),
            .auth_len       (auth_len),
            .auth_ack       (1'b0),
            .auth_ok        (1'b0),
            .m_axi_awaddr   (t_awaddr),
            .m_axi_awlen    (t_awlen),
            .m_axi_awsize   (t_awsize),
            .m_axi_awburst  (t_awburst),
            .m_axi_awprot   (t_awprot),
            .m_axi_awvalid  (t_awvalid),
            .m_axi_awready  (t_awready),
            .m_axi_wdata    (t_wdata),
            .m_axi_wstrb    (t_wstrb),
            .m_axi_wlast    (t_wlast),
            .m_axi_wvalid   (t_wvalid),
            .m_axi_wready   (t_wready),
            .m_axi_bresp    (t_bresp),
            .m_axi_bvalid   (t_bvalid),
            .m_axi_bready   (t_bready),
            .m_axi_araddr   (t_araddr),
            .m_axi_arlen    (t_arlen),
            .m_axi_arsize   (t_arsize),
            .m_axi_arburst  (t_arburst),
            .m_axi_arprot   (t_arprot),
            .m_axi_arvalid  (t_arvalid),
            .m_axi_arready  (t_arready),
            .m_axi_rdata    (t_rdata),
            .m_axi_rresp    (t_rresp),
            .m_axi_rvalid   (t_rvalid),
            .m_axi_rready   (t_rready),
            .s_wr_tdata     (8'h00),
            .s_wr_tvalid    (1'b0),
            .s_wr_tready    (s_wr_tready),
            .m_rd_tdata     (m_rd_tdata),
            .m_rd_tvalid    (m_rd_tvalid),
            .m_rd_tready    (1'b0),
            .m_rd_tlast     (m_rd_tlast)
        );

        rmap_board_axi2lite #(
            .ID_WIDTH (1)
        ) u_tgt_bridge (
            .clk       (clk),
            .rst       (rst),
            .s_awid    (1'b0),
            .s_arid    (1'b0),
            .s_awaddr  (t_awaddr),
            .s_awlen   (t_awlen),
            .s_awsize  (t_awsize),
            .s_awburst (t_awburst),
            .s_awprot  (t_awprot),
            .s_awvalid (t_awvalid),
            .s_awready (t_awready),
            .s_wdata   (t_wdata),
            .s_wstrb   (t_wstrb),
            .s_wlast   (t_wlast),
            .s_wvalid  (t_wvalid),
            .s_wready  (t_wready),
            .s_bid     (t_bid),
            .s_bresp   (t_bresp),
            .s_bvalid  (t_bvalid),
            .s_bready  (t_bready),
            .s_araddr  (t_araddr),
            .s_arlen   (t_arlen),
            .s_arsize  (t_arsize),
            .s_arburst (t_arburst),
            .s_arprot  (t_arprot),
            .s_arvalid (t_arvalid),
            .s_arready (t_arready),
            .s_rid     (t_rid),
            .s_rdata   (t_rdata),
            .s_rresp   (t_rresp),
            .s_rlast   (t_rlast),
            .s_rvalid  (t_rvalid),
            .s_rready  (t_rready),
            .m_awaddr  (mem_awaddr),
            .m_awprot  (mem_awprot),
            .m_awvalid (mem_awvalid),
            .m_awready (mem_awready),
            .m_wdata   (mem_wdata),
            .m_wstrb   (mem_wstrb),
            .m_wvalid  (mem_wvalid),
            .m_wready  (mem_wready),
            .m_bresp   (mem_bresp),
            .m_bvalid  (mem_bvalid),
            .m_bready  (mem_bready),
            .m_araddr  (mem_araddr),
            .m_arprot  (mem_arprot),
            .m_arvalid (mem_arvalid),
            .m_arready (mem_arready),
            .m_rdata   (mem_rdata),
            .m_rresp   (mem_rresp),
            .m_rvalid  (mem_rvalid),
            .m_rready  (mem_rready)
        );

        wire unused_tgt = &{1'b0, t_bid, t_rid, t_rlast};
        assign dcsr_awready = 1'd0;
        assign dcsr_wready = 1'd0;
        assign dcsr_bresp = 2'd0;
        assign dcsr_bvalid = 1'd0;
        assign dcsr_arready = 1'd0;
        assign dcsr_rdata = 32'd0;
        assign dcsr_rresp = 2'd0;
        assign dcsr_rvalid = 1'd0;
        assign dmem_awaddr = 32'd0;
        assign dmem_awprot = 3'd0;
        assign dmem_awvalid = 1'd0;
        assign dmem_wdata = 32'd0;
        assign dmem_wstrb = 4'd0;
        assign dmem_wvalid = 1'd0;
        assign dmem_bready = 1'd0;
        assign dmem_araddr = 32'd0;
        assign dmem_arprot = 3'd0;
        assign dmem_arvalid = 1'd0;
        assign dmem_rready = 1'd0;
    end
    endgenerate

endmodule
