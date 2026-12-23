/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * RMAP node with an AXI4-Lite register interface.
 *
 * rmap_node (initiator + target on one SpaceWire link) configured and driven
 * through rmap_axil_regs:
 *   - target: logical address, key, enable and authorisation mode in
 *     registers; the authorisation hook ports stay available (mode 1);
 *   - initiator: command descriptor, START / ABORT, response mailbox;
 *   - write / read data through PIO FIFOs (PIO_ENABLE = 1, rmap_pio) or
 *     the external s_wr / m_rd streams (PIO_ENABLE = 0, e.g. for a data
 *     mover), selected at elaboration;
 *   - counters, sticky events and one level interrupt.
 * Single clock, synchronous reset. See docs/rmap_spec.md.
 *
 * Target enable / authorisation: with the target disabled the node is an
 * initiator-only node (5.7.1.2): incoming commands are routed to the
 * initiator, which discards them without a reply; a command the target had
 * already accepted is rejected at authorisation (status 10). Packets keep
 * being consumed. Enabled with AUTH_MODE 0 everything is accepted; with
 * AUTH_MODE 1 auth_req / auth_ack / auth_ok decide, with the command's
 * header fields on auth_* (auth_req drops without an ack if the target is
 * disabled meanwhile).
 */

`timescale 1ns / 1ps

module rmap_node_axil #(
    parameter integer ADDR_WIDTH     = 32,
    parameter integer VERIFY_BYTES   = 8,
    // Longest burst on m_axi, in words: 1 = AXI4-Lite, or a power of two from
    // 2 to 256 = AXI4 (see rmap_target.v).
    parameter integer MEM_BURST      = 1,
    parameter integer MAX_PATH       = 8,
    parameter integer PIO_ENABLE     = 1,
    parameter integer PIO_DEPTH_LOG2 = 6,
    // Set by rmap_node_axil_dma, which adds the DMA: CAP0.DMA, and ext_busy
    // is used (STATUS.DMA_BUSY, holds off START). ext_busy is ignored at 0.
    parameter integer DMA_PRESENT    = 0
) (
    input  wire                  clk,
    input  wire                  rst,

    // AXI4-Lite register slave (256-byte aperture).
    input  wire [7:0]            s_axil_awaddr,
    input  wire                  s_axil_awvalid,
    output wire                  s_axil_awready,
    input  wire [31:0]           s_axil_wdata,
    input  wire [3:0]            s_axil_wstrb,
    input  wire                  s_axil_wvalid,
    output wire                  s_axil_wready,
    output wire [1:0]            s_axil_bresp,
    output wire                  s_axil_bvalid,
    input  wire                  s_axil_bready,
    input  wire [7:0]            s_axil_araddr,
    input  wire                  s_axil_arvalid,
    output wire                  s_axil_arready,
    output wire [31:0]           s_axil_rdata,
    output wire [1:0]            s_axil_rresp,
    output wire                  s_axil_rvalid,
    input  wire                  s_axil_rready,
    output wire                  irq,

    // SpaceWire link side (N-Char AXI-Stream).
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

    // Target authorisation hook (AUTH_MODE 1).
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

    // External initiator data streams (PIO_ENABLE = 0 only; otherwise
    // s_wr_tready and m_rd_tvalid stay low).
    input  wire [7:0]            s_wr_tdata,
    input  wire                  s_wr_tvalid,
    output wire                  s_wr_tready,
    output wire [7:0]            m_rd_tdata,
    output wire                  m_rd_tvalid,
    input  wire                  m_rd_tready,
    output wire                  m_rd_tlast,

    // Command events for a data mover on those streams (rmap_dma_adapt).
    output wire                  ext_rst,       // node reset (rst or CORE_RST)
    output wire                  ext_wr_start,  // pulse: command with write data started
    output wire                  ext_rsp_done,  // pulse: response latched
    output wire                  ext_rsp_bad,   // with ext_rsp_done: discard the reply data
    output wire                  ext_rd_abandon, // an abort is dropping the reply data
    input  wire                  ext_busy       // packets of the last command still ending
);

    // Register block <-> node.
    wire                  core_rst, hold;
    wire                  node_rst = rst | core_rst;
    wire                  node_idle, tgt_idle;
    wire [7:0]            cfg_tla, cfg_key;
    wire [1:0]            auth_mode;
    wire                  tgt_enable;
    wire [31:0]           cfg_timeout;
    wire                  cmd_valid, cmd_ready;
    wire [8*MAX_PATH-1:0] cmd_path;
    wire [4:0]            cmd_path_len;
    wire [7:0]            cmd_tla, cmd_key, cmd_ila, cmd_ext;
    wire [3:0]            cmd_code;
    wire [95:0]           cmd_ra;
    wire [1:0]            cmd_ra_words;
    wire [15:0]           cmd_tid;
    wire [31:0]           cmd_addr;
    wire [23:0]           cmd_len;
    wire                  ini_abort;
    wire                  rsp_valid, rsp_ready, rsp_abort;
    wire                  ini_rd_abandon;
    wire [7:0]            rsp_status;
    wire [3:0]            rsp_err;
    wire [15:0]           rsp_tid;
    wire [23:0]           rsp_len;
    wire                  ini_stat_unexpected;
    wire [3:0]            ini_stat_unexpected_cause;
    wire                  tgt_stat_done, tgt_stat_drop;
    wire [7:0]            tgt_stat_status;
    wire [3:0]            tgt_stat_drop_cause;

    assign ext_rst        = node_rst;
    assign ext_rd_abandon = ini_rd_abandon;

    // Node data streams.
    wire [7:0]            wr_tdata;
    wire                  wr_tvalid, wr_tready;
    wire [7:0]            rd_tdata;
    wire                  rd_tvalid, rd_tready, rd_tlast;

    // PIO.
    wire                  fifo_clr;
    wire                  tx_push, tx_full;
    wire [31:0]           tx_wdata;
    wire [3:0]            tx_wstrb;
    wire [15:0]           tx_entries, tx_bytes;
    wire                  rx_pop, rx_head_valid, rx_head_last, rx_idle;
    wire [31:0]           rx_head_data;
    wire [2:0]            rx_head_nbytes;
    wire [15:0]           rx_entries, rx_bytes;

    // Authorisation gate.
    wire tgt_auth_req;
    wire ext_auth    = tgt_enable && (auth_mode == 2'd1);
    assign auth_req  = tgt_auth_req && ext_auth;
    wire node_ack    = !ext_auth || auth_ack;
    wire node_ok     = tgt_enable && (!ext_auth || auth_ok);

    rmap_axil_regs #(
        .MAX_PATH       (MAX_PATH),
        .VERIFY_BYTES   (VERIFY_BYTES),
        .ADDR_WIDTH     (ADDR_WIDTH),
        .PIO_ENABLE     (PIO_ENABLE),
        .DMA_PRESENT    (DMA_PRESENT),
        .PIO_DEPTH_LOG2 (PIO_DEPTH_LOG2)
    ) u_regs (
        .clk                 (clk),
        .rst                 (rst),
        .s_axil_awaddr       (s_axil_awaddr),
        .s_axil_awvalid      (s_axil_awvalid),
        .s_axil_awready      (s_axil_awready),
        .s_axil_wdata        (s_axil_wdata),
        .s_axil_wstrb        (s_axil_wstrb),
        .s_axil_wvalid       (s_axil_wvalid),
        .s_axil_wready       (s_axil_wready),
        .s_axil_bresp        (s_axil_bresp),
        .s_axil_bvalid       (s_axil_bvalid),
        .s_axil_bready       (s_axil_bready),
        .s_axil_araddr       (s_axil_araddr),
        .s_axil_arvalid      (s_axil_arvalid),
        .s_axil_arready      (s_axil_arready),
        .s_axil_rdata        (s_axil_rdata),
        .s_axil_rresp        (s_axil_rresp),
        .s_axil_rvalid       (s_axil_rvalid),
        .s_axil_rready       (s_axil_rready),
        .irq                 (irq),
        .core_rst            (core_rst),
        .hold                (hold),
        .node_idle           (node_idle),
        .tgt_idle            (tgt_idle),
        .auth_pending        (auth_req),
        .cfg_tla             (cfg_tla),
        .cfg_key             (cfg_key),
        .auth_mode           (auth_mode),
        .tgt_enable          (tgt_enable),
        .cfg_timeout         (cfg_timeout),
        .cmd_valid           (cmd_valid),
        .cmd_ready           (cmd_ready),
        .cmd_path            (cmd_path),
        .cmd_path_len        (cmd_path_len),
        .cmd_tla             (cmd_tla),
        .cmd_code            (cmd_code),
        .cmd_key             (cmd_key),
        .cmd_ra              (cmd_ra),
        .cmd_ra_words        (cmd_ra_words),
        .cmd_ila             (cmd_ila),
        .cmd_tid             (cmd_tid),
        .cmd_ext             (cmd_ext),
        .cmd_addr            (cmd_addr),
        .cmd_len             (cmd_len),
        .ini_abort           (ini_abort),
        .rsp_valid           (rsp_valid),
        .rsp_ready           (rsp_ready),
        .rsp_status          (rsp_status),
        .rsp_err             (rsp_err),
        .rsp_tid             (rsp_tid),
        .rsp_len             (rsp_len),
        .rsp_abort           (rsp_abort),
        .dma_busy            (ext_busy),
        .ev_wr_start         (ext_wr_start),
        .ev_rsp_done         (ext_rsp_done),
        .ev_rsp_bad          (ext_rsp_bad),
        .ini_stat_unexpected (ini_stat_unexpected),
        .ini_stat_unexpected_cause (ini_stat_unexpected_cause),
        .tgt_stat_done       (tgt_stat_done),
        .tgt_stat_status     (tgt_stat_status),
        .tgt_stat_drop       (tgt_stat_drop),
        .tgt_stat_drop_cause (tgt_stat_drop_cause),
        .fifo_clr            (fifo_clr),
        .tx_push             (tx_push),
        .tx_wdata            (tx_wdata),
        .tx_wstrb            (tx_wstrb),
        .tx_full             (tx_full),
        .tx_entries          (tx_entries),
        .tx_bytes            (tx_bytes),
        .rx_pop              (rx_pop),
        .rx_head_valid       (rx_head_valid),
        .rx_head_data        (rx_head_data),
        .rx_head_nbytes      (rx_head_nbytes),
        .rx_head_last        (rx_head_last),
        .rx_entries          (rx_entries),
        .rx_bytes            (rx_bytes),
        .rx_idle             (rx_idle)
    );

    generate
        if (PIO_ENABLE != 0) begin : g_pio
            wire [PIO_DEPTH_LOG2:0] tx_cnt, rx_cnt;

            rmap_pio #(
                .DEPTH_LOG2 (PIO_DEPTH_LOG2)
            ) u_pio (
                .clk            (clk),
                .rst            (node_rst),
                .clr            (fifo_clr),
                .rx_flush       (ini_rd_abandon),
                .tx_push        (tx_push),
                .tx_wdata       (tx_wdata),
                .tx_wstrb       (tx_wstrb),
                .tx_full        (tx_full),
                .tx_entries     (tx_cnt),
                .tx_bytes       (tx_bytes),
                .m_wr_tdata     (wr_tdata),
                .m_wr_tvalid    (wr_tvalid),
                .m_wr_tready    (wr_tready),
                .s_rd_tdata     (rd_tdata),
                .s_rd_tvalid    (rd_tvalid),
                .s_rd_tready    (rd_tready),
                .s_rd_tlast     (rd_tlast),
                .rx_pop         (rx_pop),
                .rx_head_valid  (rx_head_valid),
                .rx_head_data   (rx_head_data),
                .rx_head_nbytes (rx_head_nbytes),
                .rx_head_last   (rx_head_last),
                .rx_entries     (rx_cnt),
                .rx_bytes       (rx_bytes),
                .rx_idle        (rx_idle)
            );

            assign tx_entries = {{(15-PIO_DEPTH_LOG2){1'b0}}, tx_cnt};
            assign rx_entries = {{(15-PIO_DEPTH_LOG2){1'b0}}, rx_cnt};

            assign s_wr_tready = 1'b0;
            assign m_rd_tdata  = 8'h00;
            assign m_rd_tvalid = 1'b0;
            assign m_rd_tlast  = 1'b0;
            wire unused_ext = &{1'b0, s_wr_tdata, s_wr_tvalid, m_rd_tready};
        end else begin : g_ext
            assign wr_tdata       = s_wr_tdata;
            assign wr_tvalid      = s_wr_tvalid;
            assign s_wr_tready    = wr_tready;
            assign m_rd_tdata     = rd_tdata;
            assign m_rd_tvalid    = rd_tvalid;
            assign rd_tready      = m_rd_tready;
            assign m_rd_tlast     = rd_tlast;

            assign tx_full        = 1'b0;
            assign tx_entries     = 16'd0;
            assign tx_bytes       = 16'd0;
            assign rx_head_valid  = 1'b0;
            assign rx_head_data   = 32'h0;
            assign rx_head_nbytes = 3'd0;
            assign rx_head_last   = 1'b0;
            assign rx_entries     = 16'd0;
            assign rx_bytes       = 16'd0;
            assign rx_idle        = 1'b1;
            wire unused_pio = &{1'b0, fifo_clr, tx_push, tx_wdata, tx_wstrb, rx_pop};
        end
    endgenerate

    rmap_node #(
        .ADDR_WIDTH   (ADDR_WIDTH),
        .VERIFY_BYTES (VERIFY_BYTES),
        .MEM_BURST    (MEM_BURST),
        .MAX_PATH     (MAX_PATH)
    ) u_node (
        .clk                 (clk),
        .rst                 (node_rst),
        .hold                (hold),
        .tgt_enable          (tgt_enable),
        .s_axis_tdata        (s_axis_tdata),
        .s_axis_tvalid       (s_axis_tvalid),
        .s_axis_tready       (s_axis_tready),
        .s_axis_tlast        (s_axis_tlast),
        .s_axis_tuser        (s_axis_tuser),
        .m_axis_tdata        (m_axis_tdata),
        .m_axis_tvalid       (m_axis_tvalid),
        .m_axis_tready       (m_axis_tready),
        .m_axis_tlast        (m_axis_tlast),
        .m_axis_tuser        (m_axis_tuser),
        .m_oth_tdata         (m_oth_tdata),
        .m_oth_tvalid        (m_oth_tvalid),
        .m_oth_tready        (m_oth_tready),
        .m_oth_tlast         (m_oth_tlast),
        .m_oth_tuser         (m_oth_tuser),
        .s_oth_tdata         (s_oth_tdata),
        .s_oth_tvalid        (s_oth_tvalid),
        .s_oth_tready        (s_oth_tready),
        .s_oth_tlast         (s_oth_tlast),
        .s_oth_tuser         (s_oth_tuser),
        .cfg_tla             (cfg_tla),
        .cfg_key             (cfg_key),
        .auth_req            (tgt_auth_req),
        .auth_tla            (auth_tla),
        .auth_instr          (auth_instr),
        .auth_key            (auth_key),
        .auth_ila            (auth_ila),
        .auth_tid            (auth_tid),
        .auth_ext_addr       (auth_ext_addr),
        .auth_addr           (auth_addr),
        .auth_len            (auth_len),
        .auth_ack            (node_ack),
        .auth_ok             (node_ok),
        .tgt_stat_done       (tgt_stat_done),
        .tgt_stat_status     (tgt_stat_status),
        .tgt_stat_drop       (tgt_stat_drop),
        .tgt_stat_drop_cause (tgt_stat_drop_cause),
        .m_axi_awaddr        (m_axi_awaddr),
        .m_axi_awlen         (m_axi_awlen),
        .m_axi_awsize        (m_axi_awsize),
        .m_axi_awburst       (m_axi_awburst),
        .m_axi_awprot        (m_axi_awprot),
        .m_axi_awvalid       (m_axi_awvalid),
        .m_axi_awready       (m_axi_awready),
        .m_axi_wdata         (m_axi_wdata),
        .m_axi_wstrb         (m_axi_wstrb),
        .m_axi_wlast         (m_axi_wlast),
        .m_axi_wvalid        (m_axi_wvalid),
        .m_axi_wready        (m_axi_wready),
        .m_axi_bresp         (m_axi_bresp),
        .m_axi_bvalid        (m_axi_bvalid),
        .m_axi_bready        (m_axi_bready),
        .m_axi_araddr        (m_axi_araddr),
        .m_axi_arlen         (m_axi_arlen),
        .m_axi_arsize        (m_axi_arsize),
        .m_axi_arburst       (m_axi_arburst),
        .m_axi_arprot        (m_axi_arprot),
        .m_axi_arvalid       (m_axi_arvalid),
        .m_axi_arready       (m_axi_arready),
        .m_axi_rdata         (m_axi_rdata),
        .m_axi_rresp         (m_axi_rresp),
        .m_axi_rvalid        (m_axi_rvalid),
        .m_axi_rready        (m_axi_rready),
        .cfg_timeout         (cfg_timeout),
        .ini_abort           (ini_abort),
        .cmd_valid           (cmd_valid),
        .cmd_ready           (cmd_ready),
        .cmd_path            (cmd_path),
        .cmd_path_len        (cmd_path_len),
        .cmd_tla             (cmd_tla),
        .cmd_code            (cmd_code),
        .cmd_key             (cmd_key),
        .cmd_ra              (cmd_ra),
        .cmd_ra_words        (cmd_ra_words),
        .cmd_ila             (cmd_ila),
        .cmd_tid             (cmd_tid),
        .cmd_ext             (cmd_ext),
        .cmd_addr            (cmd_addr),
        .cmd_len             (cmd_len),
        .s_wr_tdata          (wr_tdata),
        .s_wr_tvalid         (wr_tvalid),
        .s_wr_tready         (wr_tready),
        .m_rd_tdata          (rd_tdata),
        .m_rd_tvalid         (rd_tvalid),
        .m_rd_tready         (rd_tready),
        .m_rd_tlast          (rd_tlast),
        .rsp_valid           (rsp_valid),
        .rsp_ready           (rsp_ready),
        .rsp_status          (rsp_status),
        .rsp_err             (rsp_err),
        .rsp_tid             (rsp_tid),
        .rsp_len             (rsp_len),
        .rsp_abort           (rsp_abort),
        .ini_stat_unexpected (ini_stat_unexpected),
        .ini_stat_unexpected_cause (ini_stat_unexpected_cause),
        .ini_rd_abandon      (ini_rd_abandon),
        .tgt_idle            (tgt_idle),
        .node_idle           (node_idle)
    );

endmodule
