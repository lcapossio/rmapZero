/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * AXI4 burst master for the RMAP target (rmap_target, MEM_BURST > 1).
 *
 * Two users share the master, never at the same time:
 *
 *  - Single words (req/we/addr/wdata/wstrb/ack/rdata/err), as in
 *    rmap_axil_master: one access of one beat at a time.
 *  - A stream of consecutive words through a FIFO of 2 * MEM_BURST words.
 *    start loads the first word address and, for a read, the word count.
 *      Write: st_push stores a word (while st_room); wr_end tells that no
 *             more words will come.
 *      Read:  while rd_en, words are fetched ahead and offered on
 *             st_rdata/st_rerr with st_empty low; st_pop takes one.
 *             Exactly the words asked for are read.
 *
 * Bursts are INCR, aligned to MEM_BURST words: each one ends at the next
 * multiple of MEM_BURST words or at the last word, so none crosses a 4 KiB
 * boundary and the burst boundaries depend only on the addresses. One burst
 * is outstanding at a time. A write burst starts only when all its words are
 * in the FIFO, a read burst only when the FIFO has room for all of it, so the
 * master never stalls W or R.
 *
 * st_werr pulses when a write burst is answered with an error. The caller
 * raises stop (from the next clock on) after a write or read error: the FIFO
 * is emptied, a burst in flight completes with its data discarded and no
 * other starts. busy is low once nothing is buffered or in flight.
 *
 * Beats are counted, so RLAST is not needed. Any response other than OKAY is
 * an error.
 */

`timescale 1ns / 1ps

module rmap_burst_master #(
    parameter integer ADDR_WIDTH = 32,
    parameter integer MEM_BURST  = 16       // power of two, 2..256
) (
    input  wire                  clk,
    input  wire                  rst,

    // Single words.
    input  wire                  req,
    input  wire                  we,
    input  wire [ADDR_WIDTH-1:2] addr,
    input  wire [31:0]           wdata,
    input  wire [3:0]            wstrb,
    output reg                   ack,
    output reg  [31:0]           rdata,
    output reg                   err,

    // Word stream.
    input  wire                  start,
    input  wire [ADDR_WIDTH-1:2] start_addr,
    input  wire [22:0]           start_words,
    input  wire                  stop,
    output wire                  busy,
    input  wire                  st_push,       // data on wdata / wstrb
    output wire                  st_room,       // room for two more words
    input  wire                  wr_end,
    output wire                  st_werr,
    input  wire                  rd_en,
    input  wire                  st_pop,
    output wire                  st_empty,
    output wire [31:0]           st_rdata,
    output wire                  st_rerr,

    output reg  [ADDR_WIDTH-1:0] m_axi_awaddr,
    output reg  [7:0]            m_axi_awlen,
    output reg                   m_axi_awvalid,
    input  wire                  m_axi_awready,
    output reg  [31:0]           m_axi_wdata,
    output reg  [3:0]            m_axi_wstrb,
    output reg                   m_axi_wlast,
    output reg                   m_axi_wvalid,
    input  wire                  m_axi_wready,
    input  wire [1:0]            m_axi_bresp,
    input  wire                  m_axi_bvalid,
    output reg                   m_axi_bready,
    output reg  [ADDR_WIDTH-1:0] m_axi_araddr,
    output reg  [7:0]            m_axi_arlen,
    output reg                   m_axi_arvalid,
    input  wire                  m_axi_arready,
    input  wire [31:0]           m_axi_rdata,
    input  wire [1:0]            m_axi_rresp,
    input  wire                  m_axi_rvalid,
    output reg                   m_axi_rready
);

    localparam integer BL = (MEM_BURST <= 2)  ? 1 : (MEM_BURST <= 4)   ? 2 :
                            (MEM_BURST <= 8)  ? 3 : (MEM_BURST <= 16)  ? 4 :
                            (MEM_BURST <= 32) ? 5 : (MEM_BURST <= 64)  ? 6 :
                            (MEM_BURST <= 128) ? 7 : 8;

    localparam [1:0] S_IDLE  = 2'd0;
    localparam [1:0] S_WRITE = 2'd1;
    localparam [1:0] S_READ  = 2'd2;

    reg [1:0]  state;
    reg        single;      // the access in progress is a single word
    reg [8:0]  beats;       // beats left to put on W / to take from R
    reg [ADDR_WIDTH-1:2] st_addr;       // next word of the stream
    reg [22:0] rd_left;     // words not read yet

    // ------------------------------------------------------------------
    // FIFO: {strobes, data} for writes, {error, data} for reads.
    // ------------------------------------------------------------------
    wire [35:0] head;
    wire [BL+1:0] count;
    wire        fifo_full;
    wire        r_beat = (state == S_READ) && m_axi_rvalid;
    wire        w_pop  = (state == S_WRITE) && (beats != 9'd0) &&
                         (!m_axi_wvalid || m_axi_wready);

    rmap_sync_fifo #(
        .WIDTH      (36),
        .DEPTH_LOG2 (BL + 1)
    ) u_fifo (
        .clk     (clk),
        .rst     (rst),
        .clr     (stop),
        .wr_data (st_push ? {wstrb, wdata} : {3'b000, |m_axi_rresp, m_axi_rdata}),
        .wr_en   (st_push || (r_beat && !single)),
        .full    (fifo_full),
        .rd_data (head),
        .rd_en   (st_pop || w_pop),
        .empty   (st_empty),
        .count   (count)
    );

    // Never full when written: the caller watches st_room and a read burst
    // has its room reserved.
    wire unused_full = &{1'b0, fifo_full};

    assign st_rdata = head[31:0];
    assign st_rerr  = head[32];
    assign st_room  = (count < {1'b0, {BL{1'b1}}, 1'b1});
    assign busy     = (state != S_IDLE) || !st_empty || st_push;
    assign st_werr  = (state == S_WRITE) && m_axi_bvalid && !single && |m_axi_bresp;

    // ------------------------------------------------------------------
    // Next burst: up to the next multiple of MEM_BURST words.
    // ------------------------------------------------------------------
    // Zero-extended, for ADDR_WIDTH smaller than the burst.
    wire [47:0] addr_ext = {{(50-ADDR_WIDTH){1'b0}}, st_addr};
    wire [8:0]  to_end   = MEM_BURST[8:0] - {{(9-BL){1'b0}}, addr_ext[BL-1:0]};
    wire [10:0] held     = {{(9-BL){1'b0}}, count};
    wire        w_whole  = (held >= {2'b00, to_end});
    wire        r_whole  = (rd_left >= {14'd0, to_end});
    wire [8:0]  w_len    = w_whole ? to_end : held[8:0];
    wire [8:0]  r_len    = r_whole ? to_end : rd_left[8:0];
    wire [7:0]  w_len_m1 = w_len[7:0] - 8'd1;       // 256 wraps to 255
    wire [7:0]  r_len_m1 = r_len[7:0] - 8'd1;

    wire unused_addr = &{1'b0, addr_ext[47:BL]};

    // rd_en low: the FIFO holds write data.
    wire w_go = !rd_en && !stop && !st_empty && (w_whole || wr_end);
    wire r_go = rd_en && !stop && (rd_left != 23'd0) &&
                (count <= {2'b01, {BL{1'b0}}});

    always @(posedge clk) begin
        ack <= 1'b0;
        if (rst) begin
            state         <= S_IDLE;
            single        <= 1'b0;
            beats         <= 9'd0;
            st_addr       <= {(ADDR_WIDTH-2){1'b0}};
            rd_left       <= 23'd0;
            err           <= 1'b0;
            rdata         <= 32'd0;
            m_axi_awaddr  <= {ADDR_WIDTH{1'b0}};
            m_axi_awlen   <= 8'd0;
            m_axi_awvalid <= 1'b0;
            m_axi_wdata   <= 32'd0;
            m_axi_wstrb   <= 4'd0;
            m_axi_wlast   <= 1'b0;
            m_axi_wvalid  <= 1'b0;
            m_axi_bready  <= 1'b0;
            m_axi_araddr  <= {ADDR_WIDTH{1'b0}};
            m_axi_arlen   <= 8'd0;
            m_axi_arvalid <= 1'b0;
            m_axi_rready  <= 1'b0;
        end else begin
            if (start) begin
                st_addr <= start_addr;
                rd_left <= start_words;
            end

            case (state)
                S_IDLE: begin
                    // ack is registered, so req is still high in the cycle
                    // ack pulses; do not start a second access then.
                    if (req && !ack) begin
                        single <= 1'b1;
                        beats  <= 9'd0;
                        if (we) begin
                            m_axi_awaddr  <= {addr, 2'b00};
                            m_axi_awlen   <= 8'd0;
                            m_axi_awvalid <= 1'b1;
                            m_axi_wdata   <= wdata;
                            m_axi_wstrb   <= wstrb;
                            m_axi_wlast   <= 1'b1;
                            m_axi_wvalid  <= 1'b1;
                            m_axi_bready  <= 1'b1;
                            state         <= S_WRITE;
                        end else begin
                            m_axi_araddr  <= {addr, 2'b00};
                            m_axi_arlen   <= 8'd0;
                            m_axi_arvalid <= 1'b1;
                            m_axi_rready  <= 1'b1;
                            state         <= S_READ;
                        end
                    end else if (w_go) begin
                        single        <= 1'b0;
                        beats         <= w_len;
                        m_axi_awaddr  <= {st_addr, 2'b00};
                        m_axi_awlen   <= w_len_m1;
                        m_axi_awvalid <= 1'b1;
                        m_axi_bready  <= 1'b1;
                        state         <= S_WRITE;
                    end else if (r_go) begin
                        single        <= 1'b0;
                        beats         <= r_len;
                        m_axi_araddr  <= {st_addr, 2'b00};
                        m_axi_arlen   <= r_len_m1;
                        m_axi_arvalid <= 1'b1;
                        m_axi_rready  <= 1'b1;
                        state         <= S_READ;
                    end
                end

                S_WRITE: begin
                    if (m_axi_awready)
                        m_axi_awvalid <= 1'b0;
                    if (m_axi_wready)
                        m_axi_wvalid <= 1'b0;
                    if (w_pop) begin
                        m_axi_wdata  <= head[31:0];
                        m_axi_wstrb  <= head[35:32];
                        m_axi_wlast  <= (beats == 9'd1);
                        m_axi_wvalid <= 1'b1;
                        beats        <= beats - 9'd1;
                        st_addr      <= st_addr + 1'b1;
                    end
                    // A slave may only respond after AW and the last W beat
                    // have been accepted, so B completes the access.
                    if (m_axi_bvalid) begin
                        m_axi_bready <= 1'b0;
                        err          <= |m_axi_bresp;
                        ack          <= single;
                        state        <= S_IDLE;
                    end
                end

                S_READ: begin
                    if (m_axi_arready)
                        m_axi_arvalid <= 1'b0;
                    if (m_axi_rvalid) begin
                        rdata <= m_axi_rdata;
                        err   <= |m_axi_rresp;
                        ack   <= single;
                        if (!single) begin
                            beats   <= beats - 9'd1;
                            st_addr <= st_addr + 1'b1;
                            rd_left <= rd_left - 23'd1;
                        end
                        if (single || beats == 9'd1) begin
                            m_axi_rready <= 1'b0;
                            state        <= S_IDLE;
                        end
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end

endmodule
