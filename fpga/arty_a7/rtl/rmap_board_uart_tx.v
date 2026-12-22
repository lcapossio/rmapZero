/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * 8N1 UART transmitter for the board console. One byte at a time: `start`
 * is taken while `busy` is low; `txd` idles high. DIV is the bit time in
 * clock cycles (clock / baud), 2 to 65535.
 */

`timescale 1ns / 1ps

module rmap_board_uart_tx #(
    parameter integer DIV = 868         // 100 MHz / 115200
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    input  wire [7:0] data,
    output wire       busy,
    output wire       txd
);

    localparam integer CW = 16;

    reg [CW-1:0] cnt;
    reg [3:0]    bits;      // frame bits still to send, 0 = idle
    reg [9:0]    shreg;     // {stop, data[7:0], start}, LSB first

    assign busy = (bits != 4'd0);
    assign txd  = busy ? shreg[0] : 1'b1;

    always @(posedge clk) begin
        if (rst) begin
            cnt   <= {CW{1'b0}};
            bits  <= 4'd0;
            shreg <= 10'h3FF;
        end else if (!busy) begin
            if (start) begin
                shreg <= {1'b1, data, 1'b0};
                bits  <= 4'd10;
                cnt   <= DIV[CW-1:0] - 1'b1;
            end
        end else if (cnt != {CW{1'b0}}) begin
            cnt <= cnt - 1'b1;
        end else begin
            shreg <= {1'b1, shreg[9:1]};
            bits  <= bits - 4'd1;
            cnt   <= DIV[CW-1:0] - 1'b1;
        end
    end

endmodule
