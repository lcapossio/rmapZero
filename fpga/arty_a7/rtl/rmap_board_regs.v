/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Board system registers (AXI4-Lite, 32-bit). The map is described in
 * fpga/arty_a7/board_map.py, which also generates the firmware header:
 *
 *   0x00 ID        RO  ASCII "RMBS"
 *   0x04 VERSION   RO  {major[31:16], minor[15:8], patch[7:0]}
 *   0x08 SCRATCH   RW
 *   0x0C LED       RW  [3:0] board LEDs
 *   0x10 FW_CMD    RW  host -> firmware command word (firmware clears it)
 *   0x14 FW_STATUS RW  firmware -> host status word
 *   0x18 FW_DETAIL RW  firmware -> host detail word
 *   0x1C UART      W: [7:0] byte to send (dropped while busy); R: [0] busy
 *   0x20 CLOCK_HZ  RO  system clock frequency
 *   0x24 INPUTS    RO  [3:0] board buttons (synchronised)
 *
 * Other offsets read as zero and ignore writes. Byte strobes are honoured on
 * the RW registers.
 */

`timescale 1ns / 1ps

module rmap_board_regs #(
    parameter integer CLOCK_HZ = 100000000,
    parameter integer UART_DIV = 868,
    parameter [31:0]  VERSION  = 32'h00010100
) (
    input  wire        clk,
    input  wire        rst,
    input  wire [31:0] s_axil_awaddr,
    input  wire        s_axil_awvalid,
    output wire        s_axil_awready,
    input  wire [31:0] s_axil_wdata,
    input  wire [3:0]  s_axil_wstrb,
    input  wire        s_axil_wvalid,
    output wire        s_axil_wready,
    output wire [1:0]  s_axil_bresp,
    output reg         s_axil_bvalid,
    input  wire        s_axil_bready,
    input  wire [31:0] s_axil_araddr,
    input  wire        s_axil_arvalid,
    output wire        s_axil_arready,
    output reg  [31:0] s_axil_rdata,
    output wire [1:0]  s_axil_rresp,
    output reg         s_axil_rvalid,
    input  wire        s_axil_rready,
    input  wire [3:0]  btn,
    output wire [3:0]  led,
    output wire        uart_txd
);

    localparam [31:0] ID = 32'h524D4253;   // "RMBS"

    localparam [5:0] R_ID        = 6'h00 >> 2;
    localparam [5:0] R_VERSION   = 6'h04 >> 2;
    localparam [5:0] R_SCRATCH   = 6'h08 >> 2;
    localparam [5:0] R_LED       = 6'h0C >> 2;
    localparam [5:0] R_FW_CMD    = 6'h10 >> 2;
    localparam [5:0] R_FW_STATUS = 6'h14 >> 2;
    localparam [5:0] R_FW_DETAIL = 6'h18 >> 2;
    localparam [5:0] R_UART      = 6'h1C >> 2;
    localparam [5:0] R_CLOCK_HZ  = 6'h20 >> 2;
    localparam [5:0] R_INPUTS    = 6'h24 >> 2;

    reg [31:0] scratch, fw_cmd, fw_status, fw_detail;
    reg [3:0]  led_r;
    reg [3:0]  btn_m, btn_s;

    wire idle  = !s_axil_bvalid && !s_axil_rvalid;
    wire do_wr = idle && s_axil_awvalid && s_axil_wvalid;
    wire do_rd = idle && !do_wr && s_axil_arvalid;

    assign s_axil_awready = do_wr;
    assign s_axil_wready  = do_wr;
    assign s_axil_arready = do_rd;
    assign s_axil_bresp   = 2'b00;
    assign s_axil_rresp   = 2'b00;
    assign led            = led_r;

    wire [5:0] wa = s_axil_awaddr[7:2];
    wire [5:0] ra = s_axil_araddr[7:2];
    wire       wr_hit_page = (s_axil_awaddr[11:8] == 4'h0);
    wire       rd_hit_page = (s_axil_araddr[11:8] == 4'h0);

    // Only the low 4 KB page is decoded; the crossbar has done the rest.
    wire unused_bits = &{1'b0, s_axil_awaddr[31:12], s_axil_awaddr[1:0],
                         s_axil_araddr[31:12], s_axil_araddr[1:0]};

    wire       uart_busy;
    wire       uart_start = do_wr && wr_hit_page && (wa == R_UART) && s_axil_wstrb[0];

    rmap_board_uart_tx #(
        .DIV (UART_DIV)
    ) u_uart (
        .clk   (clk),
        .rst   (rst),
        .start (uart_start),
        .data  (s_axil_wdata[7:0]),
        .busy  (uart_busy),
        .txd   (uart_txd)
    );

    function [31:0] merge;
        input [31:0] old;
        input [31:0] wdata;
        input [3:0]  strb;
        integer i;
        begin
            for (i = 0; i < 4; i = i + 1)
                merge[8*i +: 8] = strb[i] ? wdata[8*i +: 8] : old[8*i +: 8];
        end
    endfunction

    always @(posedge clk) begin
        if (rst) begin
            btn_m <= 4'd0;
            btn_s <= 4'd0;
        end else begin
            btn_m <= btn;
            btn_s <= btn_m;
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            scratch   <= 32'd0;
            fw_cmd    <= 32'd0;
            fw_status <= 32'd0;
            fw_detail <= 32'd0;
            led_r     <= 4'd0;
        end else if (do_wr && wr_hit_page) begin
            case (wa)
                R_SCRATCH:   scratch   <= merge(scratch, s_axil_wdata, s_axil_wstrb);
                R_LED:       if (s_axil_wstrb[0]) led_r <= s_axil_wdata[3:0];
                R_FW_CMD:    fw_cmd    <= merge(fw_cmd, s_axil_wdata, s_axil_wstrb);
                R_FW_STATUS: fw_status <= merge(fw_status, s_axil_wdata, s_axil_wstrb);
                R_FW_DETAIL: fw_detail <= merge(fw_detail, s_axil_wdata, s_axil_wstrb);
                default: ;
            endcase
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            s_axil_bvalid <= 1'b0;
            s_axil_rvalid <= 1'b0;
            s_axil_rdata  <= 32'd0;
        end else begin
            if (do_wr)
                s_axil_bvalid <= 1'b1;
            else if (s_axil_bready)
                s_axil_bvalid <= 1'b0;
            if (do_rd) begin
                s_axil_rvalid <= 1'b1;
                s_axil_rdata  <= 32'd0;
                if (rd_hit_page) begin
                    case (ra)
                        R_ID:        s_axil_rdata <= ID;
                        R_VERSION:   s_axil_rdata <= VERSION;
                        R_SCRATCH:   s_axil_rdata <= scratch;
                        R_LED:       s_axil_rdata <= {28'd0, led_r};
                        R_FW_CMD:    s_axil_rdata <= fw_cmd;
                        R_FW_STATUS: s_axil_rdata <= fw_status;
                        R_FW_DETAIL: s_axil_rdata <= fw_detail;
                        R_UART:      s_axil_rdata <= {31'd0, uart_busy};
                        R_CLOCK_HZ:  s_axil_rdata <= CLOCK_HZ;
                        R_INPUTS:    s_axil_rdata <= {28'd0, btn_s};
                        default:     s_axil_rdata <= 32'd0;
                    endcase
                end
            end else if (s_axil_rready) begin
                s_axil_rvalid <= 1'b0;
            end
        end
    end

endmodule
