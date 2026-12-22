/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Packet boundary adapter between the initiator's data streams (s_wr / m_rd
 * of rmap_node_axil with PIO_ENABLE = 0) and a packet DMA. It makes every
 * command own exactly one DMA packet in each direction it moves data, also
 * when the command is aborted or its reply is bad.
 *
 * Write data (tx_* from the DMA, wr_* to the initiator)
 *  - wr_start announces a command that carries write data. It owns the next
 *    DMA packet; bytes pass only while a packet is owned.
 *  - If the command ends (rsp_done) before the packet's tlast was taken, the
 *    rest of the packet is accepted and dropped, so that no byte reaches the
 *    next command. No packet is taken outside a command.
 *
 * Reply data (rd_* from the initiator, rx_* to the DMA)
 *  - The initiator delivers the data before the data CRC and the end of the
 *    packet are checked. One byte is therefore held back until the response:
 *    it leaves with rx_tlast, and rx_tuser = rsp_bad on that beat.
 *  - An aborted reply may stop without tlast. The byte held then ends the
 *    packet. If it had already been offered without tlast, one 0x00 byte is
 *    added to end it. Either way rx_tuser is set (rsp_bad).
 *  - A command that delivers no reply byte gives no packet.
 *  - While rd_abandon is high, rd_* beats are accepted and dropped, so an
 *    abort completes even if the DMA takes nothing.
 *
 * rst also forgets an owned packet: use it after a DMA fault, when the
 * packet will never come.
 */

`timescale 1ns / 1ps

module rmap_dma_adapt (
    input  wire       clk,
    input  wire       rst,

    // Command events (one-cycle pulses; rsp_bad is valid with rsp_done).
    input  wire       wr_start,
    input  wire       rsp_done,
    input  wire       rsp_bad,
    input  wire       rd_abandon,

    // Write data: DMA -> initiator.
    input  wire [7:0] tx_tdata,
    input  wire       tx_tvalid,
    output wire       tx_tready,
    input  wire       tx_tlast,
    output wire [7:0] wr_tdata,
    output wire       wr_tvalid,
    input  wire       wr_tready,

    // Reply data: initiator -> DMA.
    input  wire [7:0] rd_tdata,
    input  wire       rd_tvalid,
    output wire       rd_tready,
    output wire [7:0] rx_tdata,
    output wire       rx_tvalid,
    input  wire       rx_tready,
    output wire       rx_tlast,
    output wire       rx_tuser,

    // No owned packet and no reply data held. The next command must not
    // start before (rmap_axil_regs holds off START).
    output wire       idle
);

    // ------------------------------------------------------------------
    // Write data
    // ------------------------------------------------------------------
    reg  tx_own;        // the current command's packet has not ended yet
    reg  tx_drop;       // the command is over: drop the rest of the packet

    assign wr_tdata  = tx_tdata;
    assign wr_tvalid = tx_tvalid && tx_own && !tx_drop;
    assign tx_tready = tx_own && (tx_drop || wr_tready);

    wire tx_end = tx_tvalid && tx_tready && tx_tlast;

    always @(posedge clk) begin
        if (rst) begin
            tx_own  <= 1'b0;
            tx_drop <= 1'b0;
        end else begin
            if (tx_end) begin
                tx_own  <= 1'b0;
                tx_drop <= 1'b0;
            end else if (rsp_done && tx_own) begin
                tx_drop <= 1'b1;
            end
            if (wr_start)
                tx_own <= 1'b1;
        end
    end

    // ------------------------------------------------------------------
    // Reply data
    // ------------------------------------------------------------------
    reg       held;         // a byte is held
    reg [7:0] held_data;
    reg       offered;      // the held byte was offered without tlast
    reg       open;         // bytes of the packet have left, tlast has not
    reg       ending;       // response seen: end the packet
    reg       bad;

    // The held byte leaves without tlast once the next one is there (or once
    // it has been offered that way: a beat on offer does not change).
    wire more      = held && (offered || (rd_tvalid && !ending && !rd_abandon));
    wire last_held = held && !more && ending;
    wire last_pad  = !held && ending && open;

    assign rx_tvalid = more || last_held || last_pad;
    assign rx_tlast  = !more;
    assign rx_tuser  = !more && bad;
    assign rx_tdata  = held ? held_data : 8'h00;

    // Take a byte into an empty register, or as the held one leaves.
    assign rd_tready = rd_abandon || (!ending && (!held || rx_tready));

    wire rx_xfer = rx_tvalid && rx_tready;
    wire rd_take = rd_tvalid && rd_tready && !rd_abandon;

    always @(posedge clk) begin
        if (rst) begin
            held      <= 1'b0;
            held_data <= 8'h00;
            offered   <= 1'b0;
            open      <= 1'b0;
            ending    <= 1'b0;
            bad       <= 1'b0;
        end else begin
            offered <= more && !rx_tready;
            if (rx_xfer) begin
                held <= 1'b0;
                open <= !rx_tlast;
            end
            if (rd_take) begin
                held      <= 1'b1;
                held_data <= rd_tdata;
            end
            // rd_* is quiet by the time of the response, so the bytes of the
            // next command cannot meet the end of this one.
            if (rsp_done) begin
                ending <= held || open;
                bad    <= rsp_bad;
            end
            if (rx_xfer && rx_tlast) begin
                ending <= 1'b0;
                bad    <= 1'b0;
            end
        end
    end

    assign idle = !tx_own && !held && !open && !ending;

endmodule
