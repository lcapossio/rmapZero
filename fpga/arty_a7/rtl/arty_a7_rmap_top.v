/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * Digilent Arty A7-100T top: rmap_board_sys on the 100 MHz board clock,
 * with the vendor-specific parts kept here: the fcapz EJTAG-AXI bridge
 * (BSCANE2 on USER4, third_party/fcapz) as the host debug master, the reset
 * synchroniser and the pins. ck_rst (the red RESET button, active low) and
 * configuration both reset the system; the console is 115200 8N1 on the
 * USB-UART.
 */

`timescale 1ns / 1ps

module arty_a7_rmap_top #(
    parameter FW_MEM = "fw.mem"
) (
    input  wire       clk,          // 100 MHz
    input  wire       ck_rst,       // active low
    input  wire [3:0] btn,
    output wire [3:0] led,
    output wire       uart_rxd_out  // FPGA -> USB-UART
);

    localparam integer CLOCK_HZ = 100000000;

    // Synchronous reset: ck_rst is synchronised, then stretched for 255
    // cycles; the counter also starts full after configuration.
    reg [1:0] rstn_sync = 2'b00;
    reg [7:0] rst_cnt   = 8'hFF;
    reg       rst       = 1'b1;

    always @(posedge clk) begin
        rstn_sync <= {rstn_sync[0], ck_rst};
        if (!rstn_sync[1])
            rst_cnt <= 8'hFF;
        else if (rst_cnt != 8'd0)
            rst_cnt <= rst_cnt - 8'd1;
        rst <= (rst_cnt != 8'd0);
    end

    wire [31:0] dbg_awaddr, dbg_wdata, dbg_araddr, dbg_rdata;
    wire [7:0]  dbg_awlen, dbg_arlen;
    wire [2:0]  dbg_awsize, dbg_arsize, dbg_awprot, dbg_arprot;
    wire [1:0]  dbg_awburst, dbg_arburst, dbg_bresp, dbg_rresp;
    wire [3:0]  dbg_wstrb;
    wire        dbg_awvalid, dbg_awready, dbg_wvalid, dbg_wready, dbg_wlast;
    wire        dbg_bvalid, dbg_bready;
    wire        dbg_arvalid, dbg_arready, dbg_rvalid, dbg_rready, dbg_rlast;
    wire [0:0]  dbg_bid, dbg_rid;
    wire [255:0] dbg_tck, dbg_tck_edge, dbg_axi, dbg_axi_edge;

    fcapz_ejtagaxi_xilinx7 #(
        .ADDR_W               (32),
        .DATA_W               (32),
        .FIFO_DEPTH           (16),
        .CMD_FIFO_DEPTH       (16),
        .RESP_FIFO_DEPTH      (16),
        .CMD_FIFO_MEMORY_TYPE ("distributed"),
        .TIMEOUT              (4096),
        .DEBUG_EN             (0),
        .CHAIN                (4)
    ) u_ejtagaxi (
        .axi_clk        (clk),
        .axi_rst        (rst),
        .m_axi_awaddr   (dbg_awaddr),
        .m_axi_awlen    (dbg_awlen),
        .m_axi_awsize   (dbg_awsize),
        .m_axi_awburst  (dbg_awburst),
        .m_axi_awvalid  (dbg_awvalid),
        .m_axi_awready  (dbg_awready),
        .m_axi_awprot   (dbg_awprot),
        .m_axi_wdata    (dbg_wdata),
        .m_axi_wstrb    (dbg_wstrb),
        .m_axi_wvalid   (dbg_wvalid),
        .m_axi_wready   (dbg_wready),
        .m_axi_wlast    (dbg_wlast),
        .m_axi_bresp    (dbg_bresp),
        .m_axi_bvalid   (dbg_bvalid),
        .m_axi_bready   (dbg_bready),
        .m_axi_araddr   (dbg_araddr),
        .m_axi_arlen    (dbg_arlen),
        .m_axi_arsize   (dbg_arsize),
        .m_axi_arburst  (dbg_arburst),
        .m_axi_arvalid  (dbg_arvalid),
        .m_axi_arready  (dbg_arready),
        .m_axi_arprot   (dbg_arprot),
        .m_axi_rdata    (dbg_rdata),
        .m_axi_rresp    (dbg_rresp),
        .m_axi_rvalid   (dbg_rvalid),
        .m_axi_rlast    (dbg_rlast),
        .m_axi_rready   (dbg_rready),
        .debug_tck      (dbg_tck),
        .debug_tck_edge (dbg_tck_edge),
        .debug_axi      (dbg_axi),
        .debug_axi_edge (dbg_axi_edge)
    );

    rmap_board_sys #(
        .CLOCK_HZ  (CLOCK_HZ),
        .UART_BAUD (115200),
        .FW_MEM    (FW_MEM)
    ) u_sys (
        .clk         (clk),
        .rst         (rst),
        .dbg_awid    (1'b0),
        .dbg_awaddr  (dbg_awaddr),
        .dbg_awlen   (dbg_awlen),
        .dbg_awsize  (dbg_awsize),
        .dbg_awburst (dbg_awburst),
        .dbg_awprot  (dbg_awprot),
        .dbg_awvalid (dbg_awvalid),
        .dbg_awready (dbg_awready),
        .dbg_wdata   (dbg_wdata),
        .dbg_wstrb   (dbg_wstrb),
        .dbg_wlast   (dbg_wlast),
        .dbg_wvalid  (dbg_wvalid),
        .dbg_wready  (dbg_wready),
        .dbg_bid     (dbg_bid),
        .dbg_bresp   (dbg_bresp),
        .dbg_bvalid  (dbg_bvalid),
        .dbg_bready  (dbg_bready),
        .dbg_arid    (1'b0),
        .dbg_araddr  (dbg_araddr),
        .dbg_arlen   (dbg_arlen),
        .dbg_arsize  (dbg_arsize),
        .dbg_arburst (dbg_arburst),
        .dbg_arprot  (dbg_arprot),
        .dbg_arvalid (dbg_arvalid),
        .dbg_arready (dbg_arready),
        .dbg_rid     (dbg_rid),
        .dbg_rdata   (dbg_rdata),
        .dbg_rresp   (dbg_rresp),
        .dbg_rlast   (dbg_rlast),
        .dbg_rvalid  (dbg_rvalid),
        .dbg_rready  (dbg_rready),
        .btn         (btn),
        .led         (led),
        .uart_txd    (uart_rxd_out)
    );

endmodule
