/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * SpaceWire RMAP target (ECSS-E-ST-50-52C).
 *
 * Consumes RMAP command packets from an 8-bit SpaceWire N-Char AXI-Stream
 * (one beat per character; the tlast beat is the end-of-packet marker with
 * tdata/tuser = 0 for EOP, 1 for EEP), executes them on a 32-bit AXI4-Lite
 * or AXI4 master (MEM_BURST) and emits RMAP replies on an N-Char AXI-Stream.
 *
 * Supported commands: read (single/incrementing), write (single/
 * incrementing, with or without verify, with or without reply) and
 * read-modify-write (incrementing). Non-verified writes stream data to
 * memory as it arrives; verified writes and RMW buffer up to VERIFY_BYTES
 * (data + mask for RMW) and only touch memory after the data CRC and EOP
 * have been checked.
 *
 * Memory address = {extended address, address}, a 40-bit byte address that
 * must fit in ADDR_WIDTH bits (else status 10). A "single address"
 * (non-incrementing) access keeps the 32-bit word address fixed and walks
 * the byte lanes, so a 32-bit FIFO register at an aligned address receives
 * whole words. See docs/rmap_spec.md for the full behaviour, the error
 * precedence and the reply formats.
 *
 * The target processes one command at a time: input is back-pressured while
 * a command executes or its reply is sent.
 *
 * MEM_BURST = 1: one AXI4-Lite access per word; the stream waits for it.
 * MEM_BURST > 1: incrementing reads and non-verified incrementing writes use
 * AXI4 INCR bursts of up to MEM_BURST words, buffered so that the stream
 * goes on during the memory access. All other accesses stay one word at a
 * time. After a write error the rest of that burst may still be written.
 */

`timescale 1ns / 1ps

module rmap_target #(
    parameter integer ADDR_WIDTH   = 32,
    // Verified-write buffer size in bytes; also holds RMW data + mask.
    parameter integer VERIFY_BYTES = 8,
    // Longest burst on m_axi, in words: 1 = AXI4-Lite (the burst outputs are
    // constant and may be left open), or a power of two from 2 to 256 = AXI4.
    parameter integer MEM_BURST    = 1
) (
    input  wire                  clk,
    input  wire                  rst,

    // Configuration (quasi-static).
    input  wire [7:0]            cfg_tla,
    input  wire [7:0]            cfg_key,

    // Command packets in (N-Char stream).
    input  wire [7:0]            s_axis_tdata,
    input  wire                  s_axis_tvalid,
    output wire                  s_axis_tready,
    input  wire                  s_axis_tlast,
    input  wire [0:0]            s_axis_tuser,

    // Reply packets out (N-Char stream).
    output reg  [7:0]            m_axis_tdata,
    output reg                   m_axis_tvalid,
    input  wire                  m_axis_tready,
    output reg                   m_axis_tlast,
    output reg  [0:0]            m_axis_tuser,

    // Authorisation hook. auth_req rises once per well-formed command after
    // the command-code, TLA, key and address-range checks (for RMW only
    // after the data and mask have been received and verified, 5.5.3.4.15);
    // respond with auth_ack (any latency, including combinationally) and
    // auth_ok. Tie auth_ack to auth_req and auth_ok high to accept
    // everything. The auth_* fields are the command's header fields
    // (5.3.3.4.8, 5.4.3.4.9, 5.5.3.4.15), stable while auth_req is high.
    output reg                   auth_req,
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

    // Per-command status: stat_done pulses when a command packet has been
    // fully handled (reply EOP/EEP accepted on m_axis, or no reply
    // required, and no memory access left in flight), with the RMAP status code
    // in stat_status. stat_drop pulses for packets discarded without reply,
    // with the reason in stat_drop_cause: 1 header CRC error, 2 incomplete
    // header (or empty packet) ended by EOP, 3 incomplete header (or empty
    // packet) ended by EEP, 4 EEP immediately after the header, 5 reply
    // packet, 6 non-RMAP protocol identifier.
    output reg                   stat_done,
    output reg  [7:0]            stat_status,
    output reg                   stat_drop,
    output reg  [3:0]            stat_drop_cause,

    // AXI4-Lite or AXI4 master (32-bit data, no IDs, RLAST not needed).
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

    // No command in progress: waiting for the first character of a packet,
    // no reply beat held and no authorisation request pending.
    output wire                  idle
);

    // ------------------------------------------------------------------
    // Constants
    // ------------------------------------------------------------------
    localparam [7:0] PROTOCOL_ID = 8'h01;

    localparam [7:0] ST_OK          = 8'd0;
    localparam [7:0] ST_GENERAL     = 8'd1;
    localparam [7:0] ST_UNUSED_CMD  = 8'd2;
    localparam [7:0] ST_BAD_KEY     = 8'd3;
    localparam [7:0] ST_BAD_DCRC    = 8'd4;
    localparam [7:0] ST_EARLY_EOP   = 8'd5;
    localparam [7:0] ST_TOO_MUCH    = 8'd6;
    localparam [7:0] ST_EEP         = 8'd7;
    localparam [7:0] ST_VERIFY_OVR  = 8'd9;
    localparam [7:0] ST_NOT_AUTH    = 8'd10;
    localparam [7:0] ST_RMW_LEN     = 8'd11;
    localparam [7:0] ST_BAD_TLA     = 8'd12;

    localparam [3:0] DROP_HDR_CRC   = 4'd1;
    localparam [3:0] DROP_HDR_EOP   = 4'd2;
    localparam [3:0] DROP_HDR_EEP   = 4'd3;
    localparam [3:0] DROP_EEP_POST  = 4'd4;
    localparam [3:0] DROP_REPLY     = 4'd5;
    localparam [3:0] DROP_PROTOCOL  = 4'd6;

    localparam [23:0]  VB_LEN  = VERIFY_BYTES[23:0];
    localparam integer VB_BITS = (VERIFY_BYTES <= 8)  ? 3 :
                                 (VERIFY_BYTES <= 16) ? 4 :
                                 (VERIFY_BYTES <= 32) ? 5 : 6;

    localparam [4:0] S_HDR      = 5'd0;
    localparam [4:0] S_DISCARD  = 5'd1;
    localparam [4:0] S_CHECK    = 5'd2;
    localparam [4:0] S_AUTH     = 5'd3;
    localparam [4:0] S_SKIP     = 5'd4;
    localparam [4:0] S_RD_EOP   = 5'd5;
    localparam [4:0] S_DATA     = 5'd6;
    localparam [4:0] S_DCRC     = 5'd7;
    localparam [4:0] S_EOP      = 5'd8;
    localparam [4:0] S_POST     = 5'd9;
    localparam [4:0] S_WR_WAIT  = 5'd10;
    localparam [4:0] S_EXEC     = 5'd11;
    localparam [4:0] S_RD_PRE   = 5'd12;
    localparam [4:0] S_REPLY    = 5'd13;
    localparam [4:0] S_TX_PATH  = 5'd14;
    localparam [4:0] S_TX_HDR   = 5'd15;
    localparam [4:0] S_TX_DATA  = 5'd16;
    localparam [4:0] S_TX_DCRC  = 5'd17;
    localparam [4:0] S_TX_EOP   = 5'd18;
    localparam [4:0] S_TX_EEP   = 5'd19;
    localparam [4:0] S_DONE     = 5'd20;
    localparam [4:0] S_RMW_CHK  = 5'd21;

    // verilator coverage_off
    initial begin
        if (ADDR_WIDTH < 3 || ADDR_WIDTH > 40) begin
            $display("rmap_target: ADDR_WIDTH must be in [3,40], got %0d", ADDR_WIDTH);
            $finish;
        end
        if (VERIFY_BYTES < 8 || VERIFY_BYTES > 64) begin
            $display("rmap_target: VERIFY_BYTES must be in [8,64], got %0d", VERIFY_BYTES);
            $finish;
        end
        if (MEM_BURST < 1 || MEM_BURST > 256 || (MEM_BURST & (MEM_BURST - 1)) != 0) begin
            $display("rmap_target: MEM_BURST must be a power of two in [1,256], got %0d", MEM_BURST);
            $finish;
        end
    end
    // verilator coverage_on

    // ------------------------------------------------------------------
    // State
    // ------------------------------------------------------------------
    reg [4:0]  state;
    reg [4:0]  hidx;          // header byte index (RX) / reply byte index (TX)
    reg [7:0]  rx_crc;
    reg [7:0]  tx_crc;
    reg [7:0]  status;
    reg [23:0] dcnt;          // data byte counter (RX data, exec, TX data)
    reg [23:0] nbytes;        // memory bytes touched (len, or len/2 for RMW)

    // Captured command header.
    reg [7:0]  h_tla;
    reg [7:0]  h_instr;
    reg [7:0]  h_key;
    reg [95:0] h_ra;          // reply address, byte i at [8*i +: 8]
    reg [7:0]  h_ila;
    reg [15:0] h_tid;
    reg [7:0]  h_ext;
    reg [31:0] h_addr;
    reg [23:0] h_len;
    reg [3:0]  ra_first;      // first reply address byte sent
    reg        post_hdr;      // no body character received yet
    reg        authed;        // RMW: authorisation passed
    reg        done_pend;     // stat_done once the reply marker is taken
    reg [3:0]  drop_why;      // S_DISCARD: stat_drop_cause at the end marker

    // Verify / RMW buffer and RMW old-data buffer.
    reg [7:0]  vbuf [0:VERIFY_BYTES-1];
    reg [31:0] oldbuf;        // RMW old data, byte i at [8*i +: 8]

    // Memory access state.
    reg [ADDR_WIDTH-1:0] cur_addr;
    reg [ADDR_WIDTH-1:0] base_addr;
    reg [31:0] acc_data;      // write word accumulator
    reg [3:0]  acc_strb;
    reg        mem_req;
    reg        mem_we;
    reg [ADDR_WIDTH-1:2] mem_addr;    // word address
    reg [31:0] mem_wdata;
    reg [3:0]  mem_wstrb;
    reg        mem_fail;
    reg [31:0] rc_word;       // read cache: last word read
    reg        rc_valid;

    // Word stream to and from the burst master (MEM_BURST > 1).
    reg         st_push;      // mem_wdata / mem_wstrb go to the stream
    reg         rd_on;        // a burst read is in progress
    wire        st_room;
    wire        st_busy;
    wire        st_werr;
    wire        st_empty;
    wire [31:0] st_rdata;
    wire        st_rerr;

    wire        mem_ack;
    wire [31:0] mem_rdata;
    wire        mem_err;

    // ------------------------------------------------------------------
    // Instruction decode
    // ------------------------------------------------------------------
    wire [3:0] cmd_code   = h_instr[5:2];
    wire       c_write    = cmd_code[3];
    wire       c_verify   = cmd_code[2];
    wire       c_reply    = cmd_code[1];
    wire       c_inc      = cmd_code[0];
    wire       c_rmw      = (cmd_code == 4'b0111);
    // RMW authorisation (TLA, key, range, user) follows data verification.
    wire       c_defer    = c_rmw & (h_instr[7:6] == 2'b01);
    wire       c_read     = (cmd_code[3:1] == 3'b001);
    wire       c_valid    = c_write | c_read | c_rmw;
    wire       c_type_ok  = (h_instr[7:6] == 2'b01);
    wire       c_stream   = c_write & ~c_verify;   // write data as it arrives
    // Accesses that use bursts.
    wire       c_burst    = (MEM_BURST > 1) & c_inc;
    wire       c_bwr      = c_burst & c_stream;
    wire       c_brd      = c_burst & c_read;
    wire [4:0] ra_bytes   = {1'b0, h_instr[1:0], 2'b00};
    wire       wr_reply   = h_instr[5];            // reply format: write reply

    // ------------------------------------------------------------------
    // Header field capture index: rel = position after the reply address.
    // ------------------------------------------------------------------
    wire [4:0] rel_idx    = hidx - 5'd4 - ra_bytes;
    wire       in_ra      = (hidx >= 5'd4) && (hidx < (5'd4 + ra_bytes));
    wire       after_ra   = (hidx >= (5'd4 + ra_bytes));

    // ------------------------------------------------------------------
    // CRC
    // ------------------------------------------------------------------
    wire [7:0] rx_crc_next;
    rmap_crc8 u_rx_crc (.crc_in(rx_crc), .data(s_axis_tdata), .crc_out(rx_crc_next));

    reg  [7:0] tx_byte;
    wire [7:0] tx_crc_next;
    rmap_crc8 u_tx_crc (.crc_in(tx_crc), .data(tx_byte), .crc_out(tx_crc_next));

    // ------------------------------------------------------------------
    // Header checks (combinational from captured header, used in S_CHECK)
    // ------------------------------------------------------------------
    wire [23:0] nbytes_c   = c_rmw ? {1'b0, h_len[23:1]} : h_len;
    wire [40:0] full_addr  = {1'b0, h_ext, h_addr};
    wire [40:0] end_addr   = full_addr + {17'd0, nbytes_c};
    wire [40:0] addr_limit = 41'd1 << ADDR_WIDTH;
    wire        range_err  = (full_addr >= addr_limit) ||
                             (c_inc && (end_addr > addr_limit));
    // Registered copy, for timing: the last header field (data length LS)
    // is captured at least one cycle before the header CRC, so range_err_r
    // is valid from S_CHECK on.
    reg         range_err_r;
    wire        rmw_len_ok = (h_len == 24'd0) || (h_len == 24'd2) ||
                             (h_len == 24'd4) || (h_len == 24'd6) ||
                             (h_len == 24'd8);

    // The instruction is checked before the TLA and key, in the standard's
    // order (5.x.3.4 before 5.x.3.5).
    reg [7:0] hdr_status;
    always @(*) begin
        if (!c_type_ok || !c_valid)
            hdr_status = ST_UNUSED_CMD;
        else if (!c_defer && h_tla != cfg_tla)
            hdr_status = ST_BAD_TLA;
        else if (!c_defer && h_key != cfg_key)
            hdr_status = ST_BAD_KEY;
        else if (c_rmw && !rmw_len_ok)
            hdr_status = ST_RMW_LEN;
        else if (c_write && c_verify && (h_len > VB_LEN))
            hdr_status = ST_VERIFY_OVR;
        else if (!c_defer && range_err_r)
            hdr_status = ST_NOT_AUTH;
        else
            hdr_status = ST_OK;
    end

    // Deferred RMW checks, after the data CRC (5.5.3.5).
    reg [7:0] rmw_status;
    always @(*) begin
        if (h_tla != cfg_tla)
            rmw_status = ST_BAD_TLA;
        else if (h_key != cfg_key)
            rmw_status = ST_BAD_KEY;
        else if (range_err_r)
            rmw_status = ST_NOT_AUTH;
        else
            rmw_status = ST_OK;
    end

    // First reply address byte sent: leading 0x00 bytes are stripped, but
    // an all-zero field still sends a single 0x00 (5.1.6d).
    reg [3:0] ra_first_c;
    integer   ri;
    always @(*) begin
        ra_first_c = ra_bytes[3:0] - 4'd1;
        for (ri = 11; ri >= 0; ri = ri - 1)
            if ((ri < ra_bytes) && (h_ra[8*ri +: 8] != 8'h00))
                ra_first_c = ri[3:0];
    end

    // ------------------------------------------------------------------
    // Byte-lane helpers
    // ------------------------------------------------------------------
    wire       out_free = !m_axis_tvalid || m_axis_tready;
    wire [1:0] lane = cur_addr[1:0];
    wire [ADDR_WIDTH-1:0] next_addr =
        c_inc ? cur_addr + 1'b1
              : {cur_addr[ADDR_WIDTH-1:2], cur_addr[1:0] + 2'd1};
    wire       last_byte = (dcnt == nbytes - 24'd1);
    wire [7:0] rc_byte   = rc_word[8*lane +: 8];

    // Burst read: the next word moves to rc_word when that is free or its
    // last byte leaves.
    wire       rc_used = (state == S_TX_DATA) && out_free && (lane == 2'd3);
    wire       rd_take = c_brd && ((state == S_RD_PRE) || (state == S_TX_DATA)) &&
                         !st_empty && !mem_fail && (!rc_valid || rc_used);

    // Exec stage: buffered byte, RMW mask and merged RMW byte.
    wire [7:0] buf_data  = vbuf[dcnt[VB_BITS-1:0]];
    wire [7:0] rmw_mask  = vbuf[dcnt[VB_BITS-1:0] + nbytes[VB_BITS-1:0]];
    wire [7:0] rmw_new   = (buf_data & rmw_mask) | (rc_byte & ~rmw_mask);

    // ------------------------------------------------------------------
    // Input ready
    // ------------------------------------------------------------------
    assign s_axis_tready = (state == S_HDR) || (state == S_DISCARD) ||
                           (state == S_SKIP) || (state == S_RD_EOP) ||
                           (state == S_DCRC) || (state == S_EOP) ||
                           ((state == S_DATA) && !mem_req && (!c_bwr || st_room));

    wire rx_fire  = s_axis_tvalid && s_axis_tready;
    wire rx_mark  = s_axis_tlast;           // end-of-packet marker beat
    wire rx_eep   = s_axis_tuser[0];

    assign idle = (state == S_HDR) && (hidx == 5'd0) && !m_axis_tvalid && !auth_req;

    // EEP as the first character after the header CRC: discard the packet
    // without a reply (5.3.3.4.3, 5.4.3.4.3, 5.5.3.4.3).
    wire eep_post_hdr = rx_fire && rx_mark && rx_eep && post_hdr &&
                        ((state == S_SKIP) || (state == S_RD_EOP) ||
                         (state == S_DATA) || (state == S_DCRC));

    assign auth_tla      = h_tla;
    assign auth_instr    = h_instr;
    assign auth_key      = h_key;
    assign auth_ila      = h_ila;
    assign auth_tid      = h_tid;
    assign auth_ext_addr = h_ext;
    assign auth_addr     = h_addr;
    assign auth_len      = h_len;

    // ------------------------------------------------------------------
    // Reply byte generator
    // ------------------------------------------------------------------
    wire [23:0] reply_len = (status == ST_OK) ? nbytes : 24'd0;
    wire [4:0]  hdr_last  = wr_reply ? 5'd7 : 5'd11;

    always @(*) begin
        tx_byte = 8'h00;
        case (state)
            S_TX_PATH: tx_byte = h_ra[8*hidx[3:0] +: 8];
            S_TX_HDR: begin
                case (hidx)
                    5'd0:    tx_byte = h_ila;
                    5'd1:    tx_byte = PROTOCOL_ID;
                    5'd2:    tx_byte = {2'b00, h_instr[5:0]};
                    5'd3:    tx_byte = status;
                    5'd4:    tx_byte = h_tla;
                    5'd5:    tx_byte = h_tid[15:8];
                    5'd6:    tx_byte = h_tid[7:0];
                    5'd7:    tx_byte = wr_reply ? tx_crc : 8'h00;
                    5'd8:    tx_byte = reply_len[23:16];
                    5'd9:    tx_byte = reply_len[15:8];
                    5'd10:   tx_byte = reply_len[7:0];
                    default: tx_byte = tx_crc;
                endcase
            end
            S_TX_DATA: tx_byte = c_rmw ? oldbuf[8*dcnt[1:0] +: 8] : rc_byte;
            S_TX_DCRC: tx_byte = tx_crc;
            default:   tx_byte = 8'h00;
        endcase
    end

    // ------------------------------------------------------------------
    // Main FSM
    // ------------------------------------------------------------------
    integer bi;

    always @(posedge clk) begin
        stat_done   <= 1'b0;
        stat_drop   <= 1'b0;
        range_err_r <= range_err;
        st_push     <= 1'b0;

        if (m_axis_tvalid && m_axis_tready)
            m_axis_tvalid <= 1'b0;

        // Memory access completion.
        if (mem_ack) begin
            mem_req <= 1'b0;
            if (mem_err)
                mem_fail <= 1'b1;
            if (!mem_we && !mem_err) begin
                rc_word  <= mem_rdata;
                rc_valid <= 1'b1;
            end
        end

        if (st_werr)
            mem_fail <= 1'b1;

        if (rst) begin
            state         <= S_HDR;
            rd_on         <= 1'b0;
            hidx          <= 5'd0;
            rx_crc        <= 8'h00;
            tx_crc        <= 8'h00;
            status        <= ST_OK;
            dcnt          <= 24'd0;
            nbytes        <= 24'd0;
            h_tla         <= 8'h00;
            h_instr       <= 8'h00;
            h_key         <= 8'h00;
            h_ila         <= 8'h00;
            h_tid         <= 16'h0000;
            h_ext         <= 8'h00;
            h_addr        <= 32'h0;
            h_len         <= 24'h0;
            ra_first      <= 4'd0;
            post_hdr      <= 1'b0;
            authed        <= 1'b0;
            done_pend     <= 1'b0;
            drop_why      <= 4'd0;
            stat_drop_cause <= 4'd0;
            cur_addr      <= {ADDR_WIDTH{1'b0}};
            base_addr     <= {ADDR_WIDTH{1'b0}};
            acc_data      <= 32'h0;
            acc_strb      <= 4'h0;
            mem_req       <= 1'b0;
            mem_we        <= 1'b0;
            mem_addr      <= {(ADDR_WIDTH-2){1'b0}};
            mem_wdata     <= 32'h0;
            mem_wstrb     <= 4'h0;
            mem_fail      <= 1'b0;
            rc_word       <= 32'h0;
            rc_valid      <= 1'b0;
            auth_req      <= 1'b0;
            stat_status   <= 8'h00;
            m_axis_tdata  <= 8'h00;
            m_axis_tvalid <= 1'b0;
            m_axis_tlast  <= 1'b0;
            m_axis_tuser  <= 1'b0;
            h_ra          <= 96'h0;
            oldbuf        <= 32'h0;
            for (bi = 0; bi < VERIFY_BYTES; bi = bi + 1)
                vbuf[bi] <= 8'h00;
        end else begin
            case (state)
                // ----------------------------------------------------------
                // Header reception
                // ----------------------------------------------------------
                S_HDR: begin
                    if (rx_fire) begin
                        if (rx_mark) begin
                            // Truncated header (early EOP or EEP): drop.
                            stat_drop       <= 1'b1;
                            stat_drop_cause <= rx_eep ? DROP_HDR_EEP : DROP_HDR_EOP;
                            hidx            <= 5'd0;
                            rx_crc    <= 8'h00;
                        end else begin
                            rx_crc <= rx_crc_next;
                            hidx   <= hidx + 5'd1;
                            if (hidx == 5'd0)
                                h_tla <= s_axis_tdata;
                            if (hidx == 5'd1 && s_axis_tdata != PROTOCOL_ID) begin
                                drop_why <= DROP_PROTOCOL;
                                state    <= S_DISCARD;  // not RMAP
                            end
                            if (hidx == 5'd2) begin
                                h_instr <= s_axis_tdata;
                                if (s_axis_tdata[7:6] == 2'b00) begin
                                    drop_why <= DROP_REPLY;
                                    state    <= S_DISCARD;  // reply packet
                                end
                            end
                            if (hidx == 5'd3)
                                h_key <= s_axis_tdata;
                            if (in_ra)
                                h_ra[8*(hidx[3:0] - 4'd4) +: 8] <= s_axis_tdata;
                            if (hidx > 5'd3 && after_ra) begin
                                case (rel_idx)
                                    5'd0:  h_ila         <= s_axis_tdata;
                                    5'd1:  h_tid[15:8]   <= s_axis_tdata;
                                    5'd2:  h_tid[7:0]    <= s_axis_tdata;
                                    5'd3:  h_ext         <= s_axis_tdata;
                                    5'd4:  h_addr[31:24] <= s_axis_tdata;
                                    5'd5:  h_addr[23:16] <= s_axis_tdata;
                                    5'd6:  h_addr[15:8]  <= s_axis_tdata;
                                    5'd7:  h_addr[7:0]   <= s_axis_tdata;
                                    5'd8:  h_len[23:16]  <= s_axis_tdata;
                                    5'd9:  h_len[15:8]   <= s_axis_tdata;
                                    5'd10: h_len[7:0]    <= s_axis_tdata;
                                    5'd11: begin
                                        // Header CRC byte: CRC over the
                                        // header including it must be 0.
                                        if (rx_crc_next == 8'h00) begin
                                            state <= S_CHECK;
                                        end else begin
                                            drop_why <= DROP_HDR_CRC;
                                            state    <= S_DISCARD;
                                        end
                                    end
                                    default: ;
                                endcase
                            end
                        end
                    end
                end

                S_DISCARD: begin
                    if (rx_fire && rx_mark) begin
                        stat_drop       <= 1'b1;
                        stat_drop_cause <= drop_why;
                        state           <= S_DONE;
                    end
                end

                // ----------------------------------------------------------
                // Header checks and authorisation
                // ----------------------------------------------------------
                S_CHECK: begin
                    rx_crc    <= 8'h00;          // now the data CRC
                    dcnt      <= 24'd0;
                    nbytes    <= nbytes_c;
                    cur_addr  <= full_addr[ADDR_WIDTH-1:0];
                    base_addr <= full_addr[ADDR_WIDTH-1:0];
                    ra_first  <= ra_first_c;
                    acc_strb  <= 4'h0;
                    post_hdr  <= 1'b1;
                    if (hdr_status != ST_OK) begin
                        status <= hdr_status;
                        state  <= S_SKIP;
                    end else if (c_defer) begin
                        state <= (h_len == 24'd0) ? S_DCRC : S_DATA;
                    end else begin
                        auth_req <= 1'b1;
                        state    <= S_AUTH;
                    end
                end

                // RMW: data verified, now the authorisation checks.
                S_RMW_CHK: begin
                    if (rmw_status != ST_OK) begin
                        status <= rmw_status;
                        state  <= S_REPLY;
                    end else begin
                        auth_req <= 1'b1;
                        state    <= S_AUTH;
                    end
                end

                S_AUTH: begin
                    if (auth_ack) begin
                        auth_req <= 1'b0;
                        if (!auth_ok) begin
                            status <= ST_NOT_AUTH;
                            state  <= c_defer ? S_REPLY : S_SKIP;
                        end else if (c_defer) begin
                            authed <= 1'b1;
                            state  <= S_POST;
                        end else if (c_read)
                            state <= S_RD_EOP;
                        else if (h_len == 24'd0)
                            state <= S_DCRC;
                        else
                            state <= S_DATA;
                    end
                end

                // Consume the rest of a rejected command.
                S_SKIP: begin
                    if (rx_fire && rx_mark)
                        state <= S_POST;
                end

                // ----------------------------------------------------------
                // Command body
                // ----------------------------------------------------------
                S_RD_EOP: begin
                    if (rx_fire) begin
                        if (rx_mark) begin
                            state <= S_POST;    // EEP: see eep_post_hdr
                        end else begin
                            status <= ST_TOO_MUCH;
                            state  <= S_SKIP;
                        end
                    end
                end

                S_DATA: begin
                    if (rx_fire) begin
                        if (rx_mark) begin
                            status <= rx_eep ? ST_EEP : ST_EARLY_EOP;
                            state  <= S_POST;
                        end else begin
                            rx_crc <= rx_crc_next;
                            dcnt   <= dcnt + 24'd1;
                            if (dcnt == h_len - 24'd1)
                                state <= S_DCRC;
                            if (!c_stream) begin
                                vbuf[dcnt[VB_BITS-1:0]] <= s_axis_tdata;
                            end else if (!mem_fail) begin
                                // Streamed write: merge into the word and
                                // flush on the last lane or the last byte.
                                cur_addr <= next_addr;
                                if (lane == 2'd3 || dcnt == h_len - 24'd1) begin
                                    mem_req   <= !c_bwr;
                                    st_push   <= c_bwr;
                                    mem_we    <= 1'b1;
                                    mem_addr  <= cur_addr[ADDR_WIDTH-1:2];
                                    mem_wdata <= acc_data;
                                    mem_wdata[8*lane +: 8] <= s_axis_tdata;
                                    mem_wstrb <= acc_strb | (4'b0001 << lane);
                                    acc_strb  <= 4'h0;
                                end else begin
                                    acc_data[8*lane +: 8] <= s_axis_tdata;
                                    acc_strb <= acc_strb | (4'b0001 << lane);
                                end
                            end
                        end
                    end
                end

                S_DCRC: begin
                    if (rx_fire) begin
                        if (rx_mark) begin
                            status <= rx_eep ? ST_EEP : ST_EARLY_EOP;
                            state  <= S_POST;
                        end else begin
                            rx_crc <= rx_crc_next;
                            state  <= S_EOP;
                        end
                    end
                end

                S_EOP: begin
                    if (rx_fire) begin
                        if (rx_mark) begin
                            if (rx_eep)
                                status <= ST_EEP;
                            else if (rx_crc != 8'h00)
                                status <= ST_BAD_DCRC;
                            state <= S_POST;
                        end else begin
                            status <= ST_TOO_MUCH;
                            state  <= S_SKIP;
                        end
                    end
                end

                // ----------------------------------------------------------
                // Execution
                // ----------------------------------------------------------
                // A streamed write may still be in flight, even when the
                // packet failed later; let it complete before moving on.
                S_POST: begin
                    if (!mem_req && !st_busy) begin
                        dcnt     <= 24'd0;
                        cur_addr <= base_addr;
                        acc_strb <= 4'h0;
                        rc_valid <= 1'b0;
                        if (status == ST_OK && c_defer && !authed)
                            state <= S_RMW_CHK;
                        else if (status == ST_OK && c_stream) begin
                            if (mem_fail)
                                status <= ST_GENERAL;
                            state <= S_REPLY;
                        end else if (status == ST_OK && (c_write || c_rmw) && nbytes != 24'd0)
                            state <= S_EXEC;
                        else if (status == ST_OK && c_read && nbytes != 24'd0) begin
                            rd_on <= c_brd;
                            state <= S_RD_PRE;
                        end
                        else
                            state <= S_REPLY;
                    end
                end

                // Wait for the last write to complete.
                S_WR_WAIT: begin
                    if (!mem_req) begin
                        if (mem_fail && status == ST_OK)
                            status <= ST_GENERAL;
                        state <= S_REPLY;
                    end
                end

                // Verified write / RMW from the buffer.
                S_EXEC: begin
                    if (mem_fail) begin
                        if (!mem_req) begin
                            status <= ST_GENERAL;
                            state  <= S_REPLY;
                        end
                    end else if (!mem_req) begin
                        if (c_rmw && !rc_valid) begin
                            mem_req  <= 1'b1;
                            mem_we   <= 1'b0;
                            mem_addr <= cur_addr[ADDR_WIDTH-1:2];
                        end else begin
                            if (c_rmw) begin
                                oldbuf[8*dcnt[1:0] +: 8] <= rc_byte;
                                if (lane == 2'd3)
                                    rc_valid <= 1'b0;
                            end
                            dcnt     <= dcnt + 24'd1;
                            cur_addr <= next_addr;
                            if (lane == 2'd3 || last_byte) begin
                                mem_req   <= 1'b1;
                                mem_we    <= 1'b1;
                                mem_addr  <= cur_addr[ADDR_WIDTH-1:2];
                                mem_wdata <= acc_data;
                                mem_wdata[8*lane +: 8] <= c_rmw ? rmw_new : buf_data;
                                mem_wstrb <= acc_strb | (4'b0001 << lane);
                                acc_strb  <= 4'h0;
                            end else begin
                                acc_data[8*lane +: 8] <= c_rmw ? rmw_new : buf_data;
                                acc_strb <= acc_strb | (4'b0001 << lane);
                            end
                            if (last_byte)
                                state <= S_WR_WAIT;
                        end
                    end
                end

                // Read the first word before committing to a status.
                S_RD_PRE: begin
                    if (!mem_req) begin
                        if (mem_fail) begin
                            status <= ST_GENERAL;
                            state  <= S_REPLY;
                        end else if (rc_valid) begin
                            state <= S_REPLY;
                        end else if (!c_brd) begin
                            mem_req  <= 1'b1;
                            mem_we   <= 1'b0;
                            mem_addr <= cur_addr[ADDR_WIDTH-1:2];
                        end
                    end
                end

                S_REPLY: begin
                    dcnt   <= 24'd0;
                    tx_crc <= 8'h00;
                    if (!c_reply) begin
                        stat_done   <= 1'b1;
                        stat_status <= status;
                        state       <= S_DONE;
                    end else if (ra_bytes == 5'd0) begin
                        hidx  <= 5'd0;              // empty reply path
                        state <= S_TX_HDR;
                    end else begin
                        hidx  <= {1'b0, ra_first};
                        state <= S_TX_PATH;
                    end
                end

                // ----------------------------------------------------------
                // Reply transmission
                // ----------------------------------------------------------
                S_TX_PATH: begin
                    if (out_free) begin
                        m_axis_tdata  <= tx_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        if (hidx == ra_bytes - 5'd1) begin
                            hidx  <= 5'd0;
                            state <= S_TX_HDR;
                        end else begin
                            hidx <= hidx + 5'd1;
                        end
                    end
                end

                S_TX_HDR: begin
                    if (out_free) begin
                        m_axis_tdata  <= tx_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        hidx          <= hidx + 5'd1;
                        if (hidx == hdr_last) begin
                            tx_crc <= 8'h00;
                            if (wr_reply)
                                state <= S_TX_EOP;
                            else if (reply_len != 24'd0)
                                state <= S_TX_DATA;
                            else
                                state <= S_TX_DCRC;
                        end else begin
                            tx_crc <= tx_crc_next;
                        end
                    end
                end

                S_TX_DATA: begin
                    if (c_rmw || rc_valid) begin
                        if (out_free) begin
                            m_axis_tdata  <= tx_byte;
                            m_axis_tvalid <= 1'b1;
                            m_axis_tlast  <= 1'b0;
                            m_axis_tuser  <= 1'b0;
                            tx_crc        <= tx_crc_next;
                            dcnt          <= dcnt + 24'd1;
                            if (!c_rmw) begin
                                cur_addr <= next_addr;
                                if (lane == 2'd3)
                                    rc_valid <= 1'b0;
                            end
                            if (last_byte)
                                state <= S_TX_DCRC;
                        end
                    end else if (!mem_req) begin
                        if (mem_fail) begin
                            // Read error after the header went out with
                            // status 0: terminate the reply with EEP.
                            state <= S_TX_EEP;
                        end else if (!c_brd) begin
                            mem_req  <= 1'b1;
                            mem_we   <= 1'b0;
                            mem_addr <= cur_addr[ADDR_WIDTH-1:2];
                        end
                    end
                end

                S_TX_DCRC: begin
                    if (out_free) begin
                        m_axis_tdata  <= tx_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        state         <= S_TX_EOP;
                    end
                end

                S_TX_EOP: begin
                    if (out_free) begin
                        m_axis_tdata  <= 8'h00;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b1;
                        m_axis_tuser  <= 1'b0;
                        done_pend     <= 1'b1;
                        stat_status   <= status;
                        state         <= S_DONE;
                    end
                end

                S_TX_EEP: begin
                    if (out_free) begin
                        m_axis_tdata  <= 8'h01;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b1;
                        m_axis_tuser  <= 1'b1;
                        done_pend     <= 1'b1;
                        stat_status   <= ST_GENERAL;
                        state         <= S_DONE;
                    end
                end

                // Per-packet cleanup, after any reply marker has been taken and
                // a read burst cut short by an error has drained.
                S_DONE: begin
                    if (out_free && !st_busy) begin
                        if (done_pend)
                            stat_done <= 1'b1;
                        done_pend <= 1'b0;
                        hidx      <= 5'd0;
                        rx_crc    <= 8'h00;
                        status    <= ST_OK;
                        mem_fail  <= 1'b0;
                        rc_valid  <= 1'b0;
                        acc_strb  <= 4'h0;
                        authed    <= 1'b0;
                        rd_on     <= 1'b0;
                        state     <= S_HDR;
                    end
                end

                default: state <= S_HDR;
            endcase

            // After the case: the word taken replaces the one just used up.
            if (rd_take) begin
                rc_word  <= st_rdata;
                rc_valid <= !st_rerr;
                mem_fail <= st_rerr;
            end

            if (rx_fire && state != S_HDR)
                post_hdr <= 1'b0;
            if (eep_post_hdr) begin
                stat_drop       <= 1'b1;
                stat_drop_cause <= DROP_EEP_POST;
                status          <= ST_OK;
                state           <= S_DONE;
            end
        end
    end

    // ------------------------------------------------------------------
    // Memory master
    // ------------------------------------------------------------------
    // Words touched by an incrementing access, in S_CHECK.
    wire [24:0] span_c = {1'b0, h_len} + {23'd0, full_addr[1:0]} + 25'd3;

    assign m_axi_awsize  = 3'b010;
    assign m_axi_awburst = 2'b01;
    assign m_axi_arsize  = 3'b010;
    assign m_axi_arburst = 2'b01;

    generate
    if (MEM_BURST > 1) begin : g_axi4
        // Unprivileged, secure, data access.
        assign m_axi_awprot = 3'b000;
        assign m_axi_arprot = 3'b000;

        wire unused_span = &{1'b0, span_c[1:0]};

        rmap_burst_master #(
            .ADDR_WIDTH(ADDR_WIDTH),
            .MEM_BURST (MEM_BURST)
        ) u_burst (
            .clk           (clk),
            .rst           (rst),
            .req           (mem_req),
            .we            (mem_we),
            .addr          (mem_addr),
            .wdata         (mem_wdata),
            .wstrb         (mem_wstrb),
            .ack           (mem_ack),
            .rdata         (mem_rdata),
            .err           (mem_err),
            .start         (state == S_CHECK),
            .start_addr    (full_addr[ADDR_WIDTH-1:2]),
            .start_words   (span_c[24:2]),
            .stop          (mem_fail),
            .busy          (st_busy),
            .st_push       (st_push),
            .st_room       (st_room),
            .wr_end        (state != S_DATA && !st_push),
            .st_werr       (st_werr),
            .rd_en         (rd_on),
            .st_pop        (rd_take),
            .st_empty      (st_empty),
            .st_rdata      (st_rdata),
            .st_rerr       (st_rerr),
            .m_axi_awaddr  (m_axi_awaddr),
            .m_axi_awlen   (m_axi_awlen),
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
            .m_axi_arvalid (m_axi_arvalid),
            .m_axi_arready (m_axi_arready),
            .m_axi_rdata   (m_axi_rdata),
            .m_axi_rresp   (m_axi_rresp),
            .m_axi_rvalid  (m_axi_rvalid),
            .m_axi_rready  (m_axi_rready)
        );
    end else begin : g_axil
        assign m_axi_awlen = 8'd0;
        assign m_axi_arlen = 8'd0;
        assign m_axi_wlast = 1'b1;

        assign st_room  = 1'b1;
        assign st_busy  = 1'b0;
        assign st_werr  = 1'b0;
        assign st_empty = 1'b1;
        assign st_rdata = 32'h0;
        assign st_rerr  = 1'b0;

        wire unused_burst = &{1'b0, span_c, st_push, rd_on};

        rmap_axil_master #(
            .ADDR_WIDTH(ADDR_WIDTH)
        ) u_axil (
            .clk           (clk),
            .rst           (rst),
            .req           (mem_req),
            .we            (mem_we),
            .addr          (mem_addr),
            .wdata         (mem_wdata),
            .wstrb         (mem_wstrb),
            .ack           (mem_ack),
            .rdata         (mem_rdata),
            .err           (mem_err),
            .m_axi_awaddr  (m_axi_awaddr),
            .m_axi_awprot  (m_axi_awprot),
            .m_axi_awvalid (m_axi_awvalid),
            .m_axi_awready (m_axi_awready),
            .m_axi_wdata   (m_axi_wdata),
            .m_axi_wstrb   (m_axi_wstrb),
            .m_axi_wvalid  (m_axi_wvalid),
            .m_axi_wready  (m_axi_wready),
            .m_axi_bresp   (m_axi_bresp),
            .m_axi_bvalid  (m_axi_bvalid),
            .m_axi_bready  (m_axi_bready),
            .m_axi_araddr  (m_axi_araddr),
            .m_axi_arprot  (m_axi_arprot),
            .m_axi_arvalid (m_axi_arvalid),
            .m_axi_arready (m_axi_arready),
            .m_axi_rdata   (m_axi_rdata),
            .m_axi_rresp   (m_axi_rresp),
            .m_axi_rvalid  (m_axi_rvalid),
            .m_axi_rready  (m_axi_rready)
        );
    end
    endgenerate

endmodule
