/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Packet demultiplexer for an RMAP node's receive N-Char stream.
 *
 * Looks at the first three characters of every packet (logical address,
 * protocol identifier, instruction) and forwards the whole packet to:
 *   - m_ini: RMAP replies       (protocol id 0x01, packet type 00)
 *   - m_tgt: RMAP commands      (protocol id 0x01, packet type 01/10/11; the
 *            target answers the reserved types with status 2)
 *   - m_oth: everything else    (other protocols, packets shorter than three
 *            characters)
 * With tgt_enable low the node acts as an initiator-only node (5.7.1.2):
 * commands go to m_ini as well, and the initiator discards them. The
 * destination is chosen at the third character, so a packet in progress
 * keeps its destination.
 * The three characters are held in a small buffer and replayed, then the
 * rest of the packet passes straight through (combinational valid/ready).
 * Cost: three idle cycles per packet.
 *
 * No character is accepted during reset. hold stops a new packet from
 * being accepted (a packet already started runs to its end marker), so the
 * node can be brought to a packet boundary and reset without cutting a
 * packet.
 */

`timescale 1ns / 1ps

module rmap_rx_demux (
    input  wire       clk,
    input  wire       rst,
    input  wire       hold,
    input  wire       tgt_enable,

    input  wire [7:0] s_axis_tdata,
    input  wire       s_axis_tvalid,
    output wire       s_axis_tready,
    input  wire       s_axis_tlast,
    input  wire [0:0] s_axis_tuser,

    output wire [7:0] m_tgt_tdata,
    output wire       m_tgt_tvalid,
    input  wire       m_tgt_tready,
    output wire       m_tgt_tlast,
    output wire [0:0] m_tgt_tuser,

    output wire [7:0] m_ini_tdata,
    output wire       m_ini_tvalid,
    input  wire       m_ini_tready,
    output wire       m_ini_tlast,
    output wire [0:0] m_ini_tuser,

    output wire [7:0] m_oth_tdata,
    output wire       m_oth_tvalid,
    input  wire       m_oth_tready,
    output wire       m_oth_tlast,
    output wire [0:0] m_oth_tuser,

    output wire       idle          // between packets
);

    localparam [1:0] S_COLLECT = 2'd0;
    localparam [1:0] S_REPLAY  = 2'd1;
    localparam [1:0] S_PASS    = 2'd2;

    localparam [1:0] D_TGT = 2'd0;
    localparam [1:0] D_INI = 2'd1;
    localparam [1:0] D_OTH = 2'd2;

    reg [1:0]  state;
    reg [1:0]  dest;
    reg [1:0]  cnt;          // beats collected / replayed
    reg [1:0]  num;          // beats held in the buffer
    reg [23:0] buf_data;     // beat i at [8*i +: 8]
    reg [2:0]  buf_last;
    reg [2:0]  buf_user;

    // Selected output beat.
    wire       pass   = (state == S_PASS);
    wire [7:0] o_data = pass ? s_axis_tdata    : buf_data[8*cnt +: 8];
    wire       o_last = pass ? s_axis_tlast    : buf_last[cnt];
    wire       o_user = pass ? s_axis_tuser[0] : buf_user[cnt];
    wire       o_valid = pass ? s_axis_tvalid  : (state == S_REPLAY);

    reg o_ready;
    always @(*) begin
        case (dest)
            D_TGT:   o_ready = m_tgt_tready;
            D_INI:   o_ready = m_ini_tready;
            default: o_ready = m_oth_tready;
        endcase
    end

    assign s_axis_tready = !rst && (((state == S_COLLECT) && !(hold && cnt == 2'd0)) ||
                                    (pass && o_ready));

    assign m_tgt_tdata  = o_data;
    assign m_tgt_tlast  = o_last;
    assign m_tgt_tuser  = o_user;
    assign m_tgt_tvalid = o_valid && (dest == D_TGT) && (state != S_COLLECT);
    assign m_ini_tdata  = o_data;
    assign m_ini_tlast  = o_last;
    assign m_ini_tuser  = o_user;
    assign m_ini_tvalid = o_valid && (dest == D_INI) && (state != S_COLLECT);
    assign m_oth_tdata  = o_data;
    assign m_oth_tlast  = o_last;
    assign m_oth_tuser  = o_user;
    assign m_oth_tvalid = o_valid && (dest == D_OTH) && (state != S_COLLECT);

    assign idle = (state == S_COLLECT) && (cnt == 2'd0);

    wire s_fire = s_axis_tvalid && s_axis_tready;
    wire o_fire = o_valid && o_ready && (state != S_COLLECT);

    always @(posedge clk) begin
        if (rst) begin
            state    <= S_COLLECT;
            dest     <= D_OTH;
            cnt      <= 2'd0;
            num      <= 2'd0;
            buf_data <= 24'h0;
            buf_last <= 3'b000;
            buf_user <= 3'b000;
        end else begin
            case (state)
                S_COLLECT: begin
                    if (s_fire) begin
                        buf_data[8*cnt +: 8] <= s_axis_tdata;
                        buf_last[cnt]        <= s_axis_tlast;
                        buf_user[cnt]        <= s_axis_tuser[0];
                        if (s_axis_tlast) begin
                            dest  <= D_OTH;
                            num   <= cnt;
                            cnt   <= 2'd0;
                            state <= S_REPLAY;
                        end else if (cnt == 2'd2) begin
                            if (buf_data[15:8] != 8'h01)
                                dest <= D_OTH;
                            else if (s_axis_tdata[7:6] == 2'b00 || !tgt_enable)
                                dest <= D_INI;
                            else
                                dest <= D_TGT;
                            num   <= 2'd2;
                            cnt   <= 2'd0;
                            state <= S_REPLAY;
                        end else begin
                            cnt <= cnt + 2'd1;
                        end
                    end
                end

                S_REPLAY: begin
                    if (o_fire) begin
                        if (cnt == num) begin
                            cnt   <= 2'd0;
                            state <= buf_last[cnt] ? S_COLLECT : S_PASS;
                        end else begin
                            cnt <= cnt + 2'd1;
                        end
                    end
                end

                S_PASS: begin
                    if (o_fire && s_axis_tlast)
                        state <= S_COLLECT;
                end

                default: state <= S_COLLECT;
            endcase
        end
    end

endmodule
