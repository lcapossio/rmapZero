/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Programmed-I/O payload FIFOs between 32-bit register accesses and the
 * initiator's 8-bit write-data / read-data streams.
 *
 * TX: each push is one FIFO entry {wstrb, wdata}; the strobed bytes are sent
 * on m_wr in ascending lane order (wstrb 0101 sends wdata[7:0], then
 * wdata[23:16]). The caller pushes only with a nonzero wstrb and !tx_full.
 *
 * RX: s_rd bytes are packed little-endian (first byte in [7:0]) into
 * entries {last, nbytes, data}; an entry is written when four bytes have
 * been collected or on the tlast byte. rx_head_* show the head entry;
 * rx_pop removes it (ignored when empty). s_rd is back-pressured while the
 * RX FIFO is full; while rx_flush is high s_rd bytes are accepted and
 * dropped instead (used while a command is being aborted).
 *
 * clr discards everything (both FIFOs, the TX output byte and the RX
 * packing register). Byte counts: tx_bytes = bytes not yet taken on m_wr,
 * rx_bytes = bytes in RX entries. rx_idle = no RX entry and no partial word.
 */

`timescale 1ns / 1ps

module rmap_pio #(
    parameter integer DEPTH_LOG2 = 6
) (
    input  wire                  clk,
    input  wire                  rst,
    input  wire                  clr,
    input  wire                  rx_flush,

    // TX push side.
    input  wire                  tx_push,
    input  wire [31:0]           tx_wdata,
    input  wire [3:0]            tx_wstrb,
    output wire                  tx_full,
    output wire [DEPTH_LOG2:0]   tx_entries,
    output reg  [15:0]           tx_bytes,

    // Write data to the initiator.
    output reg  [7:0]            m_wr_tdata,
    output reg                   m_wr_tvalid,
    input  wire                  m_wr_tready,

    // Read data from the initiator.
    input  wire [7:0]            s_rd_tdata,
    input  wire                  s_rd_tvalid,
    output wire                  s_rd_tready,
    input  wire                  s_rd_tlast,

    // RX pop side.
    input  wire                  rx_pop,
    output wire                  rx_head_valid,
    output wire [31:0]           rx_head_data,
    output wire [2:0]            rx_head_nbytes,
    output wire                  rx_head_last,
    output wire [DEPTH_LOG2:0]   rx_entries,
    output reg  [15:0]           rx_bytes,
    output wire                  rx_idle
);

    // ------------------------------------------------------------------
    // TX
    // ------------------------------------------------------------------
    wire [35:0] tx_head;
    wire        tx_empty;
    reg  [3:0]  tx_done;      // lanes of the head entry already sent

    wire [3:0] tx_left = tx_head[35:32] & ~tx_done;
    reg  [1:0] tx_lane;
    always @(*) begin
        if (tx_left[0])      tx_lane = 2'd0;
        else if (tx_left[1]) tx_lane = 2'd1;
        else if (tx_left[2]) tx_lane = 2'd2;
        else                 tx_lane = 2'd3;
    end
    wire [3:0] tx_bit   = 4'b0001 << tx_lane;
    wire       tx_final = ((tx_left & ~tx_bit) == 4'h0);
    wire       tx_load  = !tx_empty && (!m_wr_tvalid || m_wr_tready);

    wire [2:0] push_n = {2'b00, tx_wstrb[0]} + {2'b00, tx_wstrb[1]} +
                        {2'b00, tx_wstrb[2]} + {2'b00, tx_wstrb[3]};
    wire       tx_take = m_wr_tvalid && m_wr_tready;
    wire       tx_acc  = tx_push && !tx_full;

    rmap_sync_fifo #(
        .WIDTH      (36),
        .DEPTH_LOG2 (DEPTH_LOG2)
    ) u_tx_fifo (
        .clk     (clk),
        .rst     (rst),
        .clr     (clr),
        .wr_data ({tx_wstrb, tx_wdata}),
        .wr_en   (tx_push),
        .full    (tx_full),
        .rd_data (tx_head),
        .rd_en   (tx_load && tx_final),
        .empty   (tx_empty),
        .count   (tx_entries)
    );

    always @(posedge clk) begin
        if (rst || clr) begin
            tx_done     <= 4'h0;
            m_wr_tdata  <= 8'h00;
            m_wr_tvalid <= 1'b0;
            tx_bytes    <= 16'd0;
        end else begin
            if (tx_load) begin
                m_wr_tdata  <= tx_head[8*tx_lane +: 8];
                m_wr_tvalid <= 1'b1;
                tx_done     <= tx_final ? 4'h0 : (tx_done | tx_bit);
            end else if (tx_take) begin
                m_wr_tvalid <= 1'b0;
            end
            tx_bytes <= tx_bytes + (tx_acc ? {13'd0, push_n} : 16'd0)
                                 - (tx_take ? 16'd1 : 16'd0);
        end
    end

    // ------------------------------------------------------------------
    // RX
    // ------------------------------------------------------------------
    wire [35:0] rx_head;
    wire        rx_empty;
    wire        rx_full;
    reg  [23:0] pk_data;      // bytes collected so far, first in [7:0]
    reg  [1:0]  pk_cnt;

    assign s_rd_tready = !rx_full || rx_flush;

    wire       rd_take  = s_rd_tvalid && s_rd_tready && !rx_flush;
    wire       pk_flush = rd_take && (s_rd_tlast || pk_cnt == 2'd3);
    wire [31:0] pk_word = {8'h00, pk_data} | ({24'h0, s_rd_tdata} << (8 * pk_cnt));
    wire [2:0]  pk_n    = {1'b0, pk_cnt} + 3'd1;
    wire        rx_rd   = rx_pop && !rx_empty;

    rmap_sync_fifo #(
        .WIDTH      (36),
        .DEPTH_LOG2 (DEPTH_LOG2)
    ) u_rx_fifo (
        .clk     (clk),
        .rst     (rst),
        .clr     (clr),
        .wr_data ({s_rd_tlast, pk_n, pk_word}),
        .wr_en   (pk_flush),
        .full    (rx_full),
        .rd_data (rx_head),
        .rd_en   (rx_pop),
        .empty   (rx_empty),
        .count   (rx_entries)
    );

    assign rx_head_valid  = !rx_empty;
    assign rx_head_data   = rx_head[31:0];
    assign rx_head_nbytes = rx_head[34:32];
    assign rx_head_last   = rx_head[35];
    assign rx_idle        = rx_empty && (pk_cnt == 2'd0);

    always @(posedge clk) begin
        if (rst || clr) begin
            pk_data  <= 24'h0;
            pk_cnt   <= 2'd0;
            rx_bytes <= 16'd0;
        end else begin
            if (pk_flush) begin
                pk_data <= 24'h0;
                pk_cnt  <= 2'd0;
            end else if (rd_take) begin
                pk_data <= pk_word[23:0];
                pk_cnt  <= pk_cnt + 2'd1;
            end
            rx_bytes <= rx_bytes + (pk_flush ? {13'd0, pk_n} : 16'd0)
                                 - (rx_rd ? {13'd0, rx_head[34:32]} : 16'd0);
        end
    end

endmodule
