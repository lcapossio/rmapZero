/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * RMAP node: initiator + target sharing one SpaceWire link.
 *
 * Connects to a SpaceWire link core through its N-Char AXI-Stream pair
 * (8-bit tdata, tlast = end-of-packet marker beat, tuser[0] = EEP), e.g.
 * spacewire_reloaded's spw_axi_top: spw m_axis -> s_axis here, m_axis here
 * -> spw s_axis.
 *
 *   s_axis -> rmap_rx_demux -> target    (RMAP commands)
 *                           -> initiator (RMAP replies)
 *                           -> m_oth     (any other packet)
 *   target replies, initiator commands, s_oth -> rmap_tx_arb -> m_axis
 *
 * If non-RMAP traffic is not used, tie m_oth_tready high (packets are
 * dropped) and s_oth_tvalid low. See rmap_target.v and rmap_initiator.v for
 * the port semantics of each side (ini_abort / rsp_abort are the
 * initiator's cmd_abort / rsp_abort). node_idle is high when no packet is in
 * progress anywhere in the node (demux, target, initiator, arbiter).
 * hold stops new work from starting: no new incoming packet is accepted
 * and no new s_oth packet is granted (packets in progress, and replies to
 * commands already accepted, finish). Tie it low unless the node is to be brought to a packet
 * boundary, e.g. before a reset. ini_rd_abandon is the initiator's
 * rd_abandon. tgt_enable low makes the node an initiator-only node: incoming
 * commands are then routed to the initiator, which discards them
 * (ini_stat_unexpected, cause 4); a command already being handled by the
 * target finishes. Tie it high for an initiator + target node.
 * For register-based control use rmap_node_axil.
 */

`timescale 1ns / 1ps

module rmap_node #(
    parameter integer ADDR_WIDTH   = 32,
    parameter integer VERIFY_BYTES = 8,
    // Longest burst on m_axi, in words: 1 = AXI4-Lite, or a power of two from
    // 2 to 256 = AXI4 (see rmap_target.v).
    parameter integer MEM_BURST    = 1,
    parameter integer MAX_PATH     = 8
) (
    input  wire                  clk,
    input  wire                  rst,
    input  wire                  hold,
    input  wire                  tgt_enable,

    // SpaceWire link N-Char streams.
    input  wire [7:0]            s_axis_tdata,
    input  wire                  s_axis_tvalid,
    output wire                  s_axis_tready,
    input  wire                  s_axis_tlast,
    input  wire [0:0]            s_axis_tuser,
    output wire [7:0]            m_axis_tdata,
    output wire                  m_axis_tvalid,
    input  wire                  m_axis_tready,
    output wire                  m_axis_tlast,
    output wire [0:0]            m_axis_tuser,

    // Non-RMAP traffic.
    output wire [7:0]            m_oth_tdata,
    output wire                  m_oth_tvalid,
    input  wire                  m_oth_tready,
    output wire                  m_oth_tlast,
    output wire [0:0]            m_oth_tuser,
    input  wire [7:0]            s_oth_tdata,
    input  wire                  s_oth_tvalid,
    output wire                  s_oth_tready,
    input  wire                  s_oth_tlast,
    input  wire [0:0]            s_oth_tuser,

    // Target configuration, authorisation and status.
    input  wire [7:0]            cfg_tla,
    input  wire [7:0]            cfg_key,
    output wire                  auth_req,
    output wire [7:0]            auth_tla,
    output wire [7:0]            auth_instr,
    output wire [7:0]            auth_key,
    output wire [7:0]            auth_ila,
    output wire [15:0]           auth_tid,
    output wire [7:0]            auth_ext_addr,
    output wire [31:0]           auth_addr,
    output wire [23:0]           auth_len,
    input  wire                  auth_ack,
    input  wire                  auth_ok,
    output wire                  tgt_stat_done,
    output wire [7:0]            tgt_stat_status,
    output wire                  tgt_stat_drop,
    output wire [3:0]            tgt_stat_drop_cause,

    // Target AXI4-Lite master.
    output wire [ADDR_WIDTH-1:0] m_axi_awaddr,
    output wire [7:0]            m_axi_awlen,
    output wire [2:0]            m_axi_awsize,
    output wire [1:0]            m_axi_awburst,
    output wire [2:0]            m_axi_awprot,
    output wire                  m_axi_awvalid,
    input  wire                  m_axi_awready,
    output wire [31:0]           m_axi_wdata,
    output wire [3:0]            m_axi_wstrb,
    output wire                  m_axi_wlast,
    output wire                  m_axi_wvalid,
    input  wire                  m_axi_wready,
    input  wire [1:0]            m_axi_bresp,
    input  wire                  m_axi_bvalid,
    output wire                  m_axi_bready,
    output wire [ADDR_WIDTH-1:0] m_axi_araddr,
    output wire [7:0]            m_axi_arlen,
    output wire [2:0]            m_axi_arsize,
    output wire [1:0]            m_axi_arburst,
    output wire [2:0]            m_axi_arprot,
    output wire                  m_axi_arvalid,
    input  wire                  m_axi_arready,
    input  wire [31:0]           m_axi_rdata,
    input  wire [1:0]            m_axi_rresp,
    input  wire                  m_axi_rvalid,
    output wire                  m_axi_rready,

    // Initiator.
    input  wire [31:0]           cfg_timeout,
    input  wire                  ini_abort,
    input  wire                  cmd_valid,
    output wire                  cmd_ready,
    input  wire [8*MAX_PATH-1:0] cmd_path,
    input  wire [4:0]            cmd_path_len,
    input  wire [7:0]            cmd_tla,
    input  wire [3:0]            cmd_code,
    input  wire [7:0]            cmd_key,
    input  wire [95:0]           cmd_ra,
    input  wire [1:0]            cmd_ra_words,
    input  wire [7:0]            cmd_ila,
    input  wire [15:0]           cmd_tid,
    input  wire [7:0]            cmd_ext,
    input  wire [31:0]           cmd_addr,
    input  wire [23:0]           cmd_len,
    input  wire [7:0]            s_wr_tdata,
    input  wire                  s_wr_tvalid,
    output wire                  s_wr_tready,
    output wire [7:0]            m_rd_tdata,
    output wire                  m_rd_tvalid,
    input  wire                  m_rd_tready,
    output wire                  m_rd_tlast,
    output wire                  rsp_valid,
    input  wire                  rsp_ready,
    output wire [7:0]            rsp_status,
    output wire [3:0]            rsp_err,
    output wire [15:0]           rsp_tid,
    output wire [23:0]           rsp_len,
    output wire                  rsp_abort,
    output wire                  ini_stat_unexpected,
    output wire [3:0]            ini_stat_unexpected_cause,
    output wire                  ini_rd_abandon,

    // Activity.
    output wire                  tgt_idle,
    output wire                  node_idle
);

    wire [7:0] tgt_rx_tdata, ini_rx_tdata, tgt_tx_tdata, ini_tx_tdata;
    wire       tgt_rx_tvalid, ini_rx_tvalid, tgt_tx_tvalid, ini_tx_tvalid;
    wire       tgt_rx_tready, ini_rx_tready, tgt_tx_tready, ini_tx_tready;
    wire       tgt_rx_tlast, ini_rx_tlast, tgt_tx_tlast, ini_tx_tlast;
    wire [0:0] tgt_rx_tuser, ini_rx_tuser, tgt_tx_tuser, ini_tx_tuser;
    wire       demux_idle, ini_idle, arb_idle;

    assign node_idle = demux_idle && tgt_idle && ini_idle && arb_idle;

    rmap_rx_demux u_demux (
        .clk           (clk),
        .rst           (rst),
        .hold          (hold),
        .tgt_enable    (tgt_enable),
        .s_axis_tdata  (s_axis_tdata),
        .s_axis_tvalid (s_axis_tvalid),
        .s_axis_tready (s_axis_tready),
        .s_axis_tlast  (s_axis_tlast),
        .s_axis_tuser  (s_axis_tuser),
        .m_tgt_tdata   (tgt_rx_tdata),
        .m_tgt_tvalid  (tgt_rx_tvalid),
        .m_tgt_tready  (tgt_rx_tready),
        .m_tgt_tlast   (tgt_rx_tlast),
        .m_tgt_tuser   (tgt_rx_tuser),
        .m_ini_tdata   (ini_rx_tdata),
        .m_ini_tvalid  (ini_rx_tvalid),
        .m_ini_tready  (ini_rx_tready),
        .m_ini_tlast   (ini_rx_tlast),
        .m_ini_tuser   (ini_rx_tuser),
        .m_oth_tdata   (m_oth_tdata),
        .m_oth_tvalid  (m_oth_tvalid),
        .m_oth_tready  (m_oth_tready),
        .m_oth_tlast   (m_oth_tlast),
        .m_oth_tuser   (m_oth_tuser),
        .idle          (demux_idle)
    );

    rmap_target #(
        .ADDR_WIDTH   (ADDR_WIDTH),
        .VERIFY_BYTES (VERIFY_BYTES),
        .MEM_BURST    (MEM_BURST)
    ) u_target (
        .clk           (clk),
        .rst           (rst),
        .cfg_tla       (cfg_tla),
        .cfg_key       (cfg_key),
        .s_axis_tdata  (tgt_rx_tdata),
        .s_axis_tvalid (tgt_rx_tvalid),
        .s_axis_tready (tgt_rx_tready),
        .s_axis_tlast  (tgt_rx_tlast),
        .s_axis_tuser  (tgt_rx_tuser),
        .m_axis_tdata  (tgt_tx_tdata),
        .m_axis_tvalid (tgt_tx_tvalid),
        .m_axis_tready (tgt_tx_tready),
        .m_axis_tlast  (tgt_tx_tlast),
        .m_axis_tuser  (tgt_tx_tuser),
        .auth_req      (auth_req),
        .auth_tla      (auth_tla),
        .auth_instr    (auth_instr),
        .auth_key      (auth_key),
        .auth_ila      (auth_ila),
        .auth_tid      (auth_tid),
        .auth_ext_addr (auth_ext_addr),
        .auth_addr     (auth_addr),
        .auth_len      (auth_len),
        .auth_ack      (auth_ack),
        .auth_ok       (auth_ok),
        .stat_done     (tgt_stat_done),
        .stat_status   (tgt_stat_status),
        .stat_drop     (tgt_stat_drop),
        .stat_drop_cause (tgt_stat_drop_cause),
        .m_axi_awaddr  (m_axi_awaddr),
        .m_axi_awlen   (m_axi_awlen),
        .m_axi_awsize  (m_axi_awsize),
        .m_axi_awburst (m_axi_awburst),
        .m_axi_awprot  (m_axi_awprot),
        .m_axi_awvalid (m_axi_awvalid),
        .m_axi_awready (m_axi_awready),
        .m_axi_wdata   (m_axi_wdata),
        .m_axi_wstrb   (m_axi_wstrb),
        .m_axi_wlast   (m_axi_wlast),
        .m_axi_wvalid  (m_axi_wvalid),
        .m_axi_wready  (m_axi_wready),
        .m_axi_bresp   (m_axi_bresp),
        .m_axi_bvalid  (m_axi_bvalid),
        .m_axi_bready  (m_axi_bready),
        .m_axi_araddr  (m_axi_araddr),
        .m_axi_arlen   (m_axi_arlen),
        .m_axi_arsize  (m_axi_arsize),
        .m_axi_arburst (m_axi_arburst),
        .m_axi_arprot  (m_axi_arprot),
        .m_axi_arvalid (m_axi_arvalid),
        .m_axi_arready (m_axi_arready),
        .m_axi_rdata   (m_axi_rdata),
        .m_axi_rresp   (m_axi_rresp),
        .m_axi_rvalid  (m_axi_rvalid),
        .m_axi_rready  (m_axi_rready),
        .idle          (tgt_idle)
    );

    rmap_initiator #(
        .MAX_PATH (MAX_PATH)
    ) u_initiator (
        .clk             (clk),
        .rst             (rst),
        .cfg_timeout     (cfg_timeout),
        .cmd_abort       (ini_abort),
        .cmd_valid       (cmd_valid),
        .cmd_ready       (cmd_ready),
        .cmd_path        (cmd_path),
        .cmd_path_len    (cmd_path_len),
        .cmd_tla         (cmd_tla),
        .cmd_code        (cmd_code),
        .cmd_key         (cmd_key),
        .cmd_ra          (cmd_ra),
        .cmd_ra_words    (cmd_ra_words),
        .cmd_ila         (cmd_ila),
        .cmd_tid         (cmd_tid),
        .cmd_ext         (cmd_ext),
        .cmd_addr        (cmd_addr),
        .cmd_len         (cmd_len),
        .s_wr_tdata      (s_wr_tdata),
        .s_wr_tvalid     (s_wr_tvalid),
        .s_wr_tready     (s_wr_tready),
        .m_axis_tdata    (ini_tx_tdata),
        .m_axis_tvalid   (ini_tx_tvalid),
        .m_axis_tready   (ini_tx_tready),
        .m_axis_tlast    (ini_tx_tlast),
        .m_axis_tuser    (ini_tx_tuser),
        .s_axis_tdata    (ini_rx_tdata),
        .s_axis_tvalid   (ini_rx_tvalid),
        .s_axis_tready   (ini_rx_tready),
        .s_axis_tlast    (ini_rx_tlast),
        .s_axis_tuser    (ini_rx_tuser),
        .m_rd_tdata      (m_rd_tdata),
        .m_rd_tvalid     (m_rd_tvalid),
        .m_rd_tready     (m_rd_tready),
        .m_rd_tlast      (m_rd_tlast),
        .rsp_valid       (rsp_valid),
        .rsp_ready       (rsp_ready),
        .rsp_status      (rsp_status),
        .rsp_err         (rsp_err),
        .rsp_tid         (rsp_tid),
        .rsp_len         (rsp_len),
        .rsp_abort       (rsp_abort),
        .stat_unexpected (ini_stat_unexpected),
        .stat_unexpected_cause (ini_stat_unexpected_cause),
        .rd_abandon      (ini_rd_abandon),
        .idle            (ini_idle)
    );

    rmap_tx_arb u_arb (
        .clk           (clk),
        .rst           (rst),
        .hold_s2       (hold),
        .s0_tdata      (tgt_tx_tdata),
        .s0_tvalid     (tgt_tx_tvalid),
        .s0_tready     (tgt_tx_tready),
        .s0_tlast      (tgt_tx_tlast),
        .s0_tuser      (tgt_tx_tuser),
        .s1_tdata      (ini_tx_tdata),
        .s1_tvalid     (ini_tx_tvalid),
        .s1_tready     (ini_tx_tready),
        .s1_tlast      (ini_tx_tlast),
        .s1_tuser      (ini_tx_tuser),
        .s2_tdata      (s_oth_tdata),
        .s2_tvalid     (s_oth_tvalid),
        .s2_tready     (s_oth_tready),
        .s2_tlast      (s_oth_tlast),
        .s2_tuser      (s_oth_tuser),
        .m_axis_tdata  (m_axis_tdata),
        .m_axis_tvalid (m_axis_tvalid),
        .m_axis_tready (m_axis_tready),
        .m_axis_tlast  (m_axis_tlast),
        .m_axis_tuser  (m_axis_tuser),
        .idle          (arb_idle)
    );

endmodule
