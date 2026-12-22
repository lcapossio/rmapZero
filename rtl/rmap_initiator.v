/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * SpaceWire RMAP initiator (ECSS-E-ST-50-52C).
 *
 * Builds RMAP command packets from a command descriptor plus a write-data
 * byte stream, sends them on an 8-bit SpaceWire N-Char AXI-Stream, matches
 * the reply, streams reply data out and reports a per-command response.
 *
 * One command is outstanding at a time. The command descriptor is accepted
 * on cmd_valid/cmd_ready; the next one is accepted only after the response
 * of the previous one has been taken on rsp_valid/rsp_ready.
 *
 *  - cmd_code is the instruction command field {write, verify, reply,
 *    increment}; codes are sent as given, so invalid ones can be used to
 *    test targets. A data field is sent for write codes (cmd_code[3]) and
 *    for read-modify-write (4'b0111); the core then takes exactly cmd_len
 *    bytes from s_wr (RMW: data bytes followed by mask bytes).
 *  - cmd_path holds the target SpaceWire address (cmd_path_len bytes, byte 0
 *    at [7:0] is sent first). cmd_ra holds the reply address field,
 *    4*cmd_ra_words bytes sent as given (byte 0 at [7:0] first), so pad it
 *    with leading 0x00 bytes.
 *  - Commands without the reply bit complete once the EOP has been
 *    accepted on m_axis.
 *  - A reply matches when its header CRC is good, its reserved byte (read
 *    and RMW replies) is zero, and its initiator logical address,
 *    instruction (command field and reply address length) and transaction
 *    identifier equal the command's. The reply target logical
 *    address is not compared: a target may return its own logical address
 *    instead of the one in the command (5.3.2.7). Other packets arriving on
 *    s_axis are discarded and counted on stat_unexpected, with the reason in
 *    stat_unexpected_cause: 1 header CRC error, 2 incomplete header (or
 *    empty packet) ended by EOP, 3 incomplete header (or empty packet)
 *    ended by EEP, 4 command packet, 5 invalid reply (reserved packet
 *    type, or reserved byte not zero), 6 reply that matches no outstanding
 *    command, 7 non-RMAP protocol identifier.
 *  - Read/RMW reply data is delivered on m_rd: exactly rsp_len bytes, tlast
 *    on the last one. If the reply is cut short the remaining bytes are
 *    padded with 0x00 and rsp_err[2] is set. The data CRC is checked after
 *    the data has been delivered (rsp_err[1]): the receiver of m_rd must
 *    discard the data when rsp_err[3:1] is not zero (5.4.3.12, 5.5.3.13).
 *  - rsp_valid rises after the last m_rd beat has been accepted.
 *  - cmd_abort: hold high until rsp_valid to abandon the current command
 *    (ignored while idle or once a response is being raised). A command
 *    packet already started is ended with an EEP (after any beat already
 *    presented on m_axis has been accepted); a matched reply being received
 *    is discarded up to its end marker without further m_rd beats (so m_rd
 *    may end without tlast, or, if the abort comes after the last data
 *    byte, with a complete packet: discard whatever m_rd delivered for an
 *    aborted command); a reply still awaited is no longer matched (it will
 *    count as unexpected). The single response then has rsp_abort set
 *    and status, err and len zero. A response already committed wins over
 *    the abort: reply complete, timeout, or the EOP of a no-reply command
 *    presented on m_axis (it cannot be withdrawn, so the command will be
 *    executed and completes normally).
 *  - rd_abandon: high while an abort is abandoning the reply data (the
 *    response will have rsp_abort set). A sink that cannot take m_rd beats
 *    may then accept and drop them; at any other time every m_rd beat
 *    belongs to the response.
 *  - idle: no command, response, reply or held output beat in progress.
 *
 * rsp_err bits: [0] timeout (no matching reply header within cfg_timeout
 * cycles of the command EOP being accepted, 0 = wait forever), [1] data CRC error, [2] reply truncated by EOP/EEP,
 * [3] reply too long (data length larger than requested, or characters
 * after the data CRC).
 */

`timescale 1ns / 1ps

module rmap_initiator #(
    // Maximum target SpaceWire address length in bytes (0..31).
    parameter integer MAX_PATH = 8
) (
    input  wire                  clk,
    input  wire                  rst,

    input  wire [31:0]           cfg_timeout,
    input  wire                  cmd_abort,

    // Command descriptor.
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

    // Write data (data field of write / RMW commands).
    input  wire [7:0]            s_wr_tdata,
    input  wire                  s_wr_tvalid,
    output wire                  s_wr_tready,

    // Command packets out (N-Char stream).
    output reg  [7:0]            m_axis_tdata,
    output reg                   m_axis_tvalid,
    input  wire                  m_axis_tready,
    output reg                   m_axis_tlast,
    output reg  [0:0]            m_axis_tuser,

    // Reply packets in (N-Char stream).
    input  wire [7:0]            s_axis_tdata,
    input  wire                  s_axis_tvalid,
    output wire                  s_axis_tready,
    input  wire                  s_axis_tlast,
    input  wire [0:0]            s_axis_tuser,

    // Reply data out.
    output reg  [7:0]            m_rd_tdata,
    output reg                   m_rd_tvalid,
    input  wire                  m_rd_tready,
    output reg                   m_rd_tlast,

    // Response.
    output reg                   rsp_valid,
    input  wire                  rsp_ready,
    output reg  [7:0]            rsp_status,
    output reg  [3:0]            rsp_err,
    output reg  [15:0]           rsp_tid,
    output reg  [23:0]           rsp_len,
    output reg                   rsp_abort,

    output reg                   stat_unexpected,
    output reg  [3:0]            stat_unexpected_cause,
    output wire                  rd_abandon,
    output wire                  idle
);

    localparam [7:0] PROTOCOL_ID = 8'h01;

    localparam [3:0] DROP_HDR_CRC   = 4'd1;
    localparam [3:0] DROP_HDR_EOP   = 4'd2;
    localparam [3:0] DROP_HDR_EEP   = 4'd3;
    localparam [3:0] DROP_COMMAND   = 4'd4;
    localparam [3:0] DROP_INVALID   = 4'd5;
    localparam [3:0] DROP_UNMATCHED = 4'd6;
    localparam [3:0] DROP_PROTOCOL  = 4'd7;

    // verilator coverage_off
    initial begin
        if (MAX_PATH < 1 || MAX_PATH > 31) begin
            $display("rmap_initiator: MAX_PATH must be in [1,31], got %0d", MAX_PATH);
            $finish;
        end
    end
    // verilator coverage_on

    // ------------------------------------------------------------------
    // Latched command
    // ------------------------------------------------------------------
    reg [8*MAX_PATH-1:0] c_path;
    reg [4:0]  c_path_len;
    reg [7:0]  c_tla;
    reg [3:0]  c_code;
    reg [7:0]  c_key;
    reg [95:0] c_ra;
    reg [1:0]  c_ra_words;
    reg [7:0]  c_ila;
    reg [15:0] c_tid;
    reg [7:0]  c_ext;
    reg [31:0] c_addr;
    reg [23:0] c_len;

    wire [7:0]  c_instr    = {2'b01, c_code, c_ra_words};
    wire        c_rmw      = (c_code == 4'b0111);
    wire        c_has_data = c_code[3] | c_rmw;
    wire        c_reply    = c_code[1];
    wire [4:0]  c_ra_bytes = {1'b0, c_ra_words, 2'b00};
    // Largest reply data length accepted for this command.
    wire [23:0] c_rd_max   = c_rmw ? {1'b0, c_len[23:1]} : c_len;

    // ------------------------------------------------------------------
    // Transmit FSM
    // ------------------------------------------------------------------
    localparam [2:0] T_IDLE  = 3'd0;
    localparam [2:0] T_PATH  = 3'd1;
    localparam [2:0] T_HDR   = 3'd2;
    localparam [2:0] T_DATA  = 3'd3;
    localparam [2:0] T_DCRC  = 3'd4;
    localparam [2:0] T_EOP   = 3'd5;
    localparam [2:0] T_WAIT  = 3'd6;    // reply / response pending
    localparam [2:0] T_EEP   = 3'd7;    // abort: end the packet with EEP

    reg [2:0]  tstate;
    reg [4:0]  tidx;
    reg [23:0] tcnt;
    reg [7:0]  tx_crc;
    reg        wait_reply;              // a reply is expected
    reg        eop_pend;                // no-reply command: EOP not yet taken
    reg        ab;                      // abort requested for this command
    reg        abrt_pend;               // abort: respond once the EEP is taken

    wire tx_free = !m_axis_tvalid || m_axis_tready;
    wire t_sending = (tstate == T_PATH) || (tstate == T_HDR) ||
                     (tstate == T_DATA) || (tstate == T_DCRC) ||
                     (tstate == T_EOP);

    assign cmd_ready   = (tstate == T_IDLE) && !rsp_valid;
    assign s_wr_tready = (tstate == T_DATA) && tx_free && !ab;

    wire [4:0] t_rel = tidx - 5'd4 - c_ra_bytes;
    wire [4:0] t_hdr_last = 5'd15 + c_ra_bytes;

    reg [7:0] t_byte;
    always @(*) begin
        t_byte = 8'h00;
        case (tstate)
            T_PATH: t_byte = c_path[8*tidx +: 8];
            T_HDR: begin
                if (tidx == 5'd0)
                    t_byte = c_tla;
                else if (tidx == 5'd1)
                    t_byte = PROTOCOL_ID;
                else if (tidx == 5'd2)
                    t_byte = c_instr;
                else if (tidx == 5'd3)
                    t_byte = c_key;
                else if (tidx < 5'd4 + c_ra_bytes)
                    t_byte = c_ra[8*(tidx[3:0] - 4'd4) +: 8];
                else begin
                    case (t_rel)
                        5'd0:    t_byte = c_ila;
                        5'd1:    t_byte = c_tid[15:8];
                        5'd2:    t_byte = c_tid[7:0];
                        5'd3:    t_byte = c_ext;
                        5'd4:    t_byte = c_addr[31:24];
                        5'd5:    t_byte = c_addr[23:16];
                        5'd6:    t_byte = c_addr[15:8];
                        5'd7:    t_byte = c_addr[7:0];
                        5'd8:    t_byte = c_len[23:16];
                        5'd9:    t_byte = c_len[15:8];
                        5'd10:   t_byte = c_len[7:0];
                        default: t_byte = tx_crc;
                    endcase
                end
            end
            T_DATA:  t_byte = s_wr_tdata;
            T_DCRC:  t_byte = tx_crc;
            default: t_byte = 8'h00;
        endcase
    end

    wire [7:0] tx_crc_next;
    rmap_crc8 u_tx_crc (.crc_in(tx_crc), .data(t_byte), .crc_out(tx_crc_next));

    // ------------------------------------------------------------------
    // Receive FSM
    // ------------------------------------------------------------------
    localparam [2:0] R_HDR     = 3'd0;
    localparam [2:0] R_DISCARD = 3'd1;
    localparam [2:0] R_DATA    = 3'd2;
    localparam [2:0] R_PAD     = 3'd3;
    localparam [2:0] R_DCRC    = 3'd4;
    localparam [2:0] R_EOP     = 3'd5;
    localparam [2:0] R_DONE    = 3'd6;

    reg [2:0]  rstate;
    reg [3:0]  ridx;
    reg [7:0]  rx_crc;
    reg [7:0]  r_ila;
    reg [7:0]  r_instr;
    reg [7:0]  r_status;
    reg [7:0]  r_tidh;
    reg [7:0]  r_tidl;
    reg        r_matched;               // current packet is our reply
    reg        r_abrt;                  // matched reply abandoned by abort
    reg        r_resv_bad;              // read/RMW reply: reserved byte not 0
    reg [3:0]  r_why;                   // R_DISCARD: stat_unexpected_cause
    reg [23:0] r_len;
    reg [23:0] rcnt;
    reg [3:0]  r_err;
    reg [31:0] tmo_cnt;
    reg        tmo_hit;

    wire rd_free = !m_rd_tvalid || m_rd_tready;

    assign s_axis_tready = (rstate == R_HDR) || (rstate == R_DISCARD) ||
                           (rstate == R_DCRC) || (rstate == R_EOP) ||
                           ((rstate == R_DATA) && rd_free);

    wire rx_fire = s_axis_tvalid && s_axis_tready;
    wire rx_mark = s_axis_tlast;

    wire [7:0] rx_crc_next;
    rmap_crc8 u_rx_crc (.crc_in(rx_crc), .data(s_axis_tdata), .crc_out(rx_crc_next));

    // Reply header field checks (the byte in flight is the header CRC).
    wire r_write    = r_instr[5];
    wire r_hdr_last = r_write ? (ridx == 4'd7) : (ridx == 4'd11);
    wire r_hdr_ok   = (rx_crc_next == 8'h00) && !r_resv_bad;
    wire r_match    = wait_reply && !tmo_hit && r_hdr_ok &&
                      (r_ila == c_ila) &&
                      (r_instr == {2'b00, c_instr[5:0]}) &&
                      ({r_tidh, r_tidl} == c_tid);

    wire r_hdr_done = (rstate == R_HDR) && rx_fire && !rx_mark &&
                      r_hdr_last && (ridx >= 4'd7);

    // Timeout: counts once the command EOP has been accepted, while a reply
    // is expected and no matching one is being received. A header that
    // matches in the expiry cycle wins.
    wire tmo_run    = wait_reply && !r_matched && !tmo_hit && !m_axis_tvalid;
    wire tmo_expire = tmo_run && !(r_hdr_done && r_match) &&
                      (cfg_timeout != 32'd0) && (tmo_cnt >= cfg_timeout - 32'd1);

    // Abort while a reply is awaited and none is being received.
    wire wait_abort = ab && wait_reply && !r_matched && !(r_hdr_done && r_match) &&
                      !tmo_expire && tx_free;

    assign rd_abandon = r_abrt;

    assign idle = (tstate == T_IDLE) && !rsp_valid && (rstate == R_HDR) &&
                  (ridx == 4'd0) && !m_axis_tvalid && !m_rd_tvalid;

    // ------------------------------------------------------------------
    // Sequential logic
    // ------------------------------------------------------------------
    always @(posedge clk) begin
        stat_unexpected <= 1'b0;
        if (m_axis_tvalid && m_axis_tready)
            m_axis_tvalid <= 1'b0;
        if (m_rd_tvalid && m_rd_tready)
            m_rd_tvalid <= 1'b0;
        if (rsp_valid && rsp_ready)
            rsp_valid <= 1'b0;

        if (rst) begin
            c_path        <= {8*MAX_PATH{1'b0}};
            c_path_len    <= 5'd0;
            c_tla         <= 8'h00;
            c_code        <= 4'h0;
            c_key         <= 8'h00;
            c_ra          <= 96'h0;
            c_ra_words    <= 2'd0;
            c_ila         <= 8'h00;
            c_tid         <= 16'h0;
            c_ext         <= 8'h00;
            c_addr        <= 32'h0;
            c_len         <= 24'h0;
            tstate        <= T_IDLE;
            tidx          <= 5'd0;
            tcnt          <= 24'd0;
            tx_crc        <= 8'h00;
            wait_reply    <= 1'b0;
            eop_pend      <= 1'b0;
            ab            <= 1'b0;
            abrt_pend     <= 1'b0;
            rstate        <= R_HDR;
            ridx          <= 4'd0;
            rx_crc        <= 8'h00;
            r_ila         <= 8'h00;
            r_instr       <= 8'h00;
            r_status      <= 8'h00;
            r_tidh        <= 8'h00;
            r_tidl        <= 8'h00;
            r_matched     <= 1'b0;
            r_abrt        <= 1'b0;
            r_resv_bad    <= 1'b0;
            r_why         <= 4'd0;
            stat_unexpected_cause <= 4'd0;
            r_len         <= 24'h0;
            rcnt          <= 24'h0;
            r_err         <= 4'h0;
            tmo_cnt       <= 32'd0;
            tmo_hit       <= 1'b0;
            m_axis_tdata  <= 8'h00;
            m_axis_tvalid <= 1'b0;
            m_axis_tlast  <= 1'b0;
            m_axis_tuser  <= 1'b0;
            m_rd_tdata    <= 8'h00;
            m_rd_tvalid   <= 1'b0;
            m_rd_tlast    <= 1'b0;
            rsp_valid     <= 1'b0;
            rsp_status    <= 8'h00;
            rsp_err       <= 4'h0;
            rsp_tid       <= 16'h0;
            rsp_len       <= 24'h0;
            rsp_abort     <= 1'b0;
        end else begin
            if (cmd_abort && (tstate != T_IDLE) && !rsp_valid)
                ab <= 1'b1;

            // ==========================================================
            // Transmit
            // ==========================================================
            if (ab && t_sending) begin
                // Abort: end the packet with EEP (the first beat has been
                // queued by the time the abort is registered).
                tstate <= T_EEP;
            end else case (tstate)
                T_IDLE: begin
                    if (cmd_valid && cmd_ready) begin
                        c_path     <= cmd_path;
                        c_path_len <= cmd_path_len;
                        c_tla      <= cmd_tla;
                        c_code     <= cmd_code;
                        c_key      <= cmd_key;
                        c_ra       <= cmd_ra;
                        c_ra_words <= cmd_ra_words;
                        c_ila      <= cmd_ila;
                        c_tid      <= cmd_tid;
                        c_ext      <= cmd_ext;
                        c_addr     <= cmd_addr;
                        c_len      <= cmd_len;
                        tidx       <= 5'd0;
                        tcnt       <= 24'd0;
                        tx_crc     <= 8'h00;
                        tstate     <= (cmd_path_len != 5'd0) ? T_PATH : T_HDR;
                    end
                end

                T_PATH: begin
                    if (tx_free) begin
                        m_axis_tdata  <= t_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        if (tidx == c_path_len - 5'd1) begin
                            tidx   <= 5'd0;
                            tstate <= T_HDR;
                        end else begin
                            tidx <= tidx + 5'd1;
                        end
                    end
                end

                T_HDR: begin
                    if (tx_free) begin
                        m_axis_tdata  <= t_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        tidx          <= tidx + 5'd1;
                        if (tidx == t_hdr_last) begin
                            tx_crc <= 8'h00;
                            if (!c_has_data)
                                tstate <= T_EOP;
                            else if (c_len == 24'd0)
                                tstate <= T_DCRC;
                            else
                                tstate <= T_DATA;
                        end else begin
                            tx_crc <= tx_crc_next;
                        end
                    end
                end

                T_DATA: begin
                    if (s_wr_tvalid && tx_free) begin
                        m_axis_tdata  <= t_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        tx_crc        <= tx_crc_next;
                        tcnt          <= tcnt + 24'd1;
                        if (tcnt == c_len - 24'd1)
                            tstate <= T_DCRC;
                    end
                end

                T_DCRC: begin
                    if (tx_free) begin
                        m_axis_tdata  <= t_byte;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b0;
                        m_axis_tuser  <= 1'b0;
                        tstate        <= T_EOP;
                    end
                end

                T_EOP: begin
                    if (tx_free) begin
                        m_axis_tdata  <= 8'h00;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b1;
                        m_axis_tuser  <= 1'b0;
                        tstate        <= T_WAIT;
                        if (c_reply) begin
                            wait_reply <= 1'b1;
                            tmo_cnt    <= 32'd0;
                            tmo_hit    <= 1'b0;
                        end else begin
                            eop_pend   <= 1'b1;
                        end
                    end
                end

                T_WAIT: begin
                    // No reply: complete once the EOP has been accepted.
                    // Otherwise the receiver (or the timeout) ends the wait
                    // and raises rsp_valid; cmd_ready waits for rsp_ready.
                    if (eop_pend) begin
                        if (m_axis_tready) begin
                            eop_pend   <= 1'b0;
                            rsp_valid  <= 1'b1;
                            rsp_status <= 8'h00;
                            rsp_err    <= 4'h0;
                            rsp_tid    <= c_tid;
                            rsp_len    <= 24'd0;
                            rsp_abort  <= 1'b0;
                            ab         <= 1'b0;
                            tstate     <= T_IDLE;
                        end
                    end else if (abrt_pend) begin
                        if (tx_free) begin
                            abrt_pend  <= 1'b0;
                            rsp_valid  <= 1'b1;
                            rsp_status <= 8'h00;
                            rsp_err    <= 4'h0;
                            rsp_tid    <= c_tid;
                            rsp_len    <= 24'd0;
                            rsp_abort  <= 1'b1;
                            ab         <= 1'b0;
                            tstate     <= T_IDLE;
                        end
                    end else if (!wait_reply) begin
                        tstate <= T_IDLE;
                    end
                end

                T_EEP: begin
                    if (tx_free) begin
                        m_axis_tdata  <= 8'h01;
                        m_axis_tvalid <= 1'b1;
                        m_axis_tlast  <= 1'b1;
                        m_axis_tuser  <= 1'b1;
                        abrt_pend     <= 1'b1;
                        tstate        <= T_WAIT;
                    end
                end

                default: tstate <= T_IDLE;
            endcase

            // ==========================================================
            // Timeout
            // ==========================================================
            if (tmo_run)
                tmo_cnt <= tmo_cnt + 32'd1;
            if (tmo_expire) begin
                tmo_hit    <= 1'b1;
                wait_reply <= 1'b0;
                rsp_valid  <= 1'b1;
                rsp_status <= 8'h00;
                rsp_err    <= 4'b0001;
                rsp_tid    <= c_tid;
                rsp_len    <= 24'd0;
                rsp_abort  <= 1'b0;
                ab         <= 1'b0;
            end
            if (wait_abort) begin
                wait_reply <= 1'b0;
                rsp_valid  <= 1'b1;
                rsp_status <= 8'h00;
                rsp_err    <= 4'h0;
                rsp_tid    <= c_tid;
                rsp_len    <= 24'd0;
                rsp_abort  <= 1'b1;
                ab         <= 1'b0;
            end

            // ==========================================================
            // Receive
            // ==========================================================
            case (rstate)
                R_HDR: begin
                    if (rx_fire) begin
                        if (rx_mark) begin
                            // Truncated header, or an empty packet.
                            stat_unexpected       <= 1'b1;
                            stat_unexpected_cause <= s_axis_tuser[0] ? DROP_HDR_EEP
                                                                     : DROP_HDR_EOP;
                            ridx   <= 4'd0;
                            rx_crc <= 8'h00;
                        end else begin
                            rx_crc <= rx_crc_next;
                            ridx   <= ridx + 4'd1;
                            case (ridx)
                                4'd0: begin
                                    r_ila      <= s_axis_tdata;
                                    r_resv_bad <= 1'b0;
                                end
                                4'd1: if (s_axis_tdata != PROTOCOL_ID) begin
                                          r_why  <= DROP_PROTOCOL;
                                          rstate <= R_DISCARD;
                                      end
                                4'd2: begin
                                    r_instr <= s_axis_tdata;
                                    if (s_axis_tdata[7:6] != 2'b00) begin
                                        // Not a reply: a command, or the
                                        // reserved bit set.
                                        r_why  <= (s_axis_tdata[7:6] == 2'b01) ? DROP_COMMAND
                                                                               : DROP_INVALID;
                                        rstate <= R_DISCARD;
                                    end
                                end
                                4'd3: r_status <= s_axis_tdata;
                                4'd5: r_tidh   <= s_axis_tdata;
                                4'd6: r_tidl   <= s_axis_tdata;
                                // Read / RMW reply reserved byte (the write
                                // reply's header CRC): must be zero.
                                4'd7: if (!r_write && s_axis_tdata != 8'h00)
                                          r_resv_bad <= 1'b1;
                                4'd8:  r_len[23:16] <= s_axis_tdata;
                                4'd9:  r_len[15:8]  <= s_axis_tdata;
                                4'd10: r_len[7:0]   <= s_axis_tdata;
                                default: ;
                            endcase
                            if (r_hdr_done) begin
                                rcnt  <= 24'd0;
                                r_err <= 4'h0;
                                if (r_match) begin
                                    r_matched <= 1'b1;
                                    rx_crc    <= 8'h00;
                                    if (r_write)
                                        rstate <= R_EOP;
                                    else if (r_len > c_rd_max) begin
                                        r_err  <= 4'b1000;
                                        rstate <= R_DISCARD;
                                    end else if (r_len == 24'd0)
                                        rstate <= R_DCRC;
                                    else
                                        rstate <= R_DATA;
                                end else begin
                                    r_why  <= (rx_crc_next != 8'h00) ? DROP_HDR_CRC :
                                              r_resv_bad             ? DROP_INVALID :
                                                                       DROP_UNMATCHED;
                                    rstate <= R_DISCARD;
                                end
                            end
                        end
                    end
                end

                R_DISCARD: begin
                    if (ab && r_matched)
                        r_abrt <= 1'b1;
                    if (rx_fire && rx_mark) begin
                        ridx   <= 4'd0;
                        rx_crc <= 8'h00;
                        if (r_matched) begin
                            // Our reply, but too long: respond.
                            rstate <= R_DONE;
                        end else begin
                            stat_unexpected       <= 1'b1;
                            stat_unexpected_cause <= r_why;
                            rstate                <= R_HDR;
                        end
                    end
                end

                R_DATA: begin
                    if (ab) begin
                        // Abort: drop the rest of the reply.
                        r_abrt <= 1'b1;
                        rstate <= (rx_fire && rx_mark) ? R_DONE : R_DISCARD;
                    end else if (rx_fire) begin
                        if (rx_mark) begin
                            // Truncated: pad the rest of the data.
                            r_err[2] <= 1'b1;
                            rstate   <= R_PAD;
                        end else begin
                            rx_crc      <= rx_crc_next;
                            m_rd_tdata  <= s_axis_tdata;
                            m_rd_tvalid <= 1'b1;
                            m_rd_tlast  <= (rcnt == r_len - 24'd1);
                            rcnt        <= rcnt + 24'd1;
                            if (rcnt == r_len - 24'd1)
                                rstate <= R_DCRC;
                        end
                    end
                end

                R_PAD: begin
                    if (ab) begin
                        r_abrt <= 1'b1;
                        rstate <= R_DONE;
                    end else if (rd_free) begin
                        m_rd_tdata  <= 8'h00;
                        m_rd_tvalid <= 1'b1;
                        m_rd_tlast  <= (rcnt == r_len - 24'd1);
                        rcnt        <= rcnt + 24'd1;
                        if (rcnt == r_len - 24'd1)
                            rstate <= R_DONE;
                    end
                end

                R_DCRC: begin
                    if (ab) begin
                        r_abrt <= 1'b1;
                        rstate <= (rx_fire && rx_mark) ? R_DONE : R_DISCARD;
                    end else if (rx_fire) begin
                        if (rx_mark) begin
                            // Missing data CRC (mandatory even for zero
                            // length): the reply was cut short.
                            r_err[2] <= 1'b1;
                            rstate   <= R_DONE;
                        end else begin
                            rx_crc <= rx_crc_next;
                            rstate <= R_EOP;
                        end
                    end
                end

                R_EOP: begin
                    if (ab) begin
                        r_abrt <= 1'b1;
                        rstate <= (rx_fire && rx_mark) ? R_DONE : R_DISCARD;
                    end else if (rx_fire) begin
                        if (rx_mark) begin
                            if (s_axis_tuser[0])
                                r_err[2] <= 1'b1;
                            else if (rx_crc != 8'h00)
                                r_err[1] <= 1'b1;
                            rstate <= R_DONE;
                        end else begin
                            r_err[3] <= 1'b1;
                            rstate   <= R_DISCARD;
                        end
                    end
                end

                R_DONE: begin
                    // Respond once the last reply data beat has been taken.
                    if (!m_rd_tvalid || m_rd_tready) begin
                        wait_reply <= 1'b0;
                        r_matched  <= 1'b0;
                        r_abrt     <= 1'b0;
                        ab         <= 1'b0;
                        rsp_valid  <= 1'b1;
                        rsp_status <= r_abrt ? 8'h00 : r_status;
                        rsp_err    <= r_abrt ? 4'h0  : r_err;
                        rsp_tid    <= c_tid;
                        rsp_len    <= r_abrt ? 24'd0 : rcnt;
                        rsp_abort  <= r_abrt;
                        ridx       <= 4'd0;
                        rx_crc     <= 8'h00;
                        rstate     <= R_HDR;
                    end
                end

                default: rstate <= R_HDR;
            endcase
        end
    end

endmodule
