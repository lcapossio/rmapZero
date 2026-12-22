/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Packet-level round-robin arbiter for an RMAP node's transmit N-Char
 * stream: three N-Char sources (0: target replies, 1: initiator commands,
 * 2: user/other traffic) share one output. A source keeps the grant until
 * the end-of-packet marker beat (tlast) has been transferred, so packets
 * are never interleaved. Arbitration takes one cycle between packets; the
 * granted source then passes straight through. While hold_s2 is high
 * source 2 is not granted a new packet (a packet in progress finishes);
 * sources 0 and 1 only finish work the node has already accepted.
 */

`timescale 1ns / 1ps

module rmap_tx_arb (
    input  wire       clk,
    input  wire       rst,
    input  wire       hold_s2,

    input  wire [7:0] s0_tdata,
    input  wire       s0_tvalid,
    output wire       s0_tready,
    input  wire       s0_tlast,
    input  wire [0:0] s0_tuser,

    input  wire [7:0] s1_tdata,
    input  wire       s1_tvalid,
    output wire       s1_tready,
    input  wire       s1_tlast,
    input  wire [0:0] s1_tuser,

    input  wire [7:0] s2_tdata,
    input  wire       s2_tvalid,
    output wire       s2_tready,
    input  wire       s2_tlast,
    input  wire [0:0] s2_tuser,

    output reg  [7:0] m_axis_tdata,
    output reg        m_axis_tvalid,
    input  wire       m_axis_tready,
    output reg        m_axis_tlast,
    output reg  [0:0] m_axis_tuser,

    output wire       idle          // no packet granted
);

    reg       locked;
    reg [1:0] grant;
    reg [1:0] last_grant;

    // Round robin: the source after the last granted one goes first.
    reg [1:0] pick;
    reg       pick_valid;
    wire s2_req = s2_tvalid & ~hold_s2;
    always @(*) begin
        pick_valid = s0_tvalid | s1_tvalid | s2_req;
        case (last_grant)
            2'd0:    pick = s1_tvalid ? 2'd1 : s2_req ? 2'd2 : 2'd0;
            2'd1:    pick = s2_req ? 2'd2 : s0_tvalid ? 2'd0 : 2'd1;
            default: pick = s0_tvalid ? 2'd0 : s1_tvalid ? 2'd1 : 2'd2;
        endcase
    end

    always @(*) begin
        case (grant)
            2'd0: begin
                m_axis_tdata  = s0_tdata;
                m_axis_tvalid = locked & s0_tvalid;
                m_axis_tlast  = s0_tlast;
                m_axis_tuser  = s0_tuser;
            end
            2'd1: begin
                m_axis_tdata  = s1_tdata;
                m_axis_tvalid = locked & s1_tvalid;
                m_axis_tlast  = s1_tlast;
                m_axis_tuser  = s1_tuser;
            end
            default: begin
                m_axis_tdata  = s2_tdata;
                m_axis_tvalid = locked & s2_tvalid;
                m_axis_tlast  = s2_tlast;
                m_axis_tuser  = s2_tuser;
            end
        endcase
    end

    assign idle = !locked;

    assign s0_tready = locked && (grant == 2'd0) && m_axis_tready;
    assign s1_tready = locked && (grant == 2'd1) && m_axis_tready;
    assign s2_tready = locked && (grant == 2'd2) && m_axis_tready;

    always @(posedge clk) begin
        if (rst) begin
            locked     <= 1'b0;
            grant      <= 2'd0;
            last_grant <= 2'd2;
        end else if (!locked) begin
            if (pick_valid) begin
                locked     <= 1'b1;
                grant      <= pick;
                last_grant <= pick;
            end
        end else if (m_axis_tvalid && m_axis_tready && m_axis_tlast) begin
            locked <= 1'b0;
        end
    end

endmodule
