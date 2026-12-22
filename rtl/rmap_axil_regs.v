/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * AXI4-Lite control/status registers of rmap_node_axil.
 *
 * 32-bit little-endian registers in a 256-byte aperture (8-bit address,
 * word decoded, the low two address bits ignored). All responses are OKAY;
 * unmapped offsets read zero and ignore writes. Write strobes apply to every
 * writable field, W1C mask and action bit. AW and W are accepted
 * independently (either order); one write and one read are handled at a
 * time, each with exactly one side effect; BVALID/RVALID are registered and
 * held until accepted. See docs/rmap_spec.md for the register map.
 *
 * Initiator commands: software writes the descriptor registers, preloads
 * write data (PIO), then ACTION.START. The descriptor and TIMEOUT are frozen
 * while BUSY. The response is latched into the RSP_* registers and DONE
 * (IRQ_STATUS[0]) is set; the next START needs DONE cleared (W1C) and the RX
 * FIFO drained. ACTION.ABORT asks the initiator to abandon the command; the
 * FIFOs are cleared in the cycle an aborted response is latched (as for
 * ACTION.FIFO_CLEAR, a TXDATA write committed in that cycle is discarded
 * with the FIFO and not counted).
 *
 * CONTROL.CORE_RST (hold-style soft reset of the node and FIFOs; the
 * registers keep their values): refused while an initiator command is in
 * progress, and the whole CONTROL write is then ignored. Otherwise it is
 * pending until the node is quiescent: hold stops new packets in both
 * directions, packets in progress finish, then core_rst asserts
 * (STATUS.CORE_RST) and stays until CORE_RST is written 0. TXDATA writes
 * are ignored while CORE_RST is set (pending or active).
 */

`timescale 1ns / 1ps

module rmap_axil_regs #(
    parameter integer MAX_PATH       = 8,
    parameter integer VERIFY_BYTES   = 8,
    parameter integer ADDR_WIDTH     = 32,     // target AXI address width
    parameter integer PIO_ENABLE     = 1,
    parameter integer DMA_PRESENT    = 0,      // CAP0.DMA; dma_busy is used
    parameter integer PIO_DEPTH_LOG2 = 6
) (
    input  wire                  clk,
    input  wire                  rst,

    // AXI4-Lite slave.
    input  wire [7:0]            s_axil_awaddr,
    input  wire                  s_axil_awvalid,
    output wire                  s_axil_awready,
    input  wire [31:0]           s_axil_wdata,
    input  wire [3:0]            s_axil_wstrb,
    input  wire                  s_axil_wvalid,
    output wire                  s_axil_wready,
    output wire [1:0]            s_axil_bresp,
    output reg                   s_axil_bvalid,
    input  wire                  s_axil_bready,
    input  wire [7:0]            s_axil_araddr,
    input  wire                  s_axil_arvalid,
    output wire                  s_axil_arready,
    output reg  [31:0]           s_axil_rdata,
    output wire [1:0]            s_axil_rresp,
    output reg                   s_axil_rvalid,
    input  wire                  s_axil_rready,

    output reg                   irq,

    // Node control / status.
    output reg                   core_rst,
    output wire                  hold,
    input  wire                  node_idle,
    input  wire                  tgt_idle,
    input  wire                  auth_pending,
    output reg  [7:0]            cfg_tla,
    output reg  [7:0]            cfg_key,
    output reg  [1:0]            auth_mode,
    output reg                   tgt_enable,
    output reg  [31:0]           cfg_timeout,

    // Initiator command / response.
    output reg                   cmd_valid,
    input  wire                  cmd_ready,
    output reg  [8*MAX_PATH-1:0] cmd_path,
    output reg  [4:0]            cmd_path_len,
    output reg  [7:0]            cmd_tla,
    output reg  [3:0]            cmd_code,
    output reg  [7:0]            cmd_key,
    output reg  [95:0]           cmd_ra,
    output reg  [1:0]            cmd_ra_words,
    output reg  [7:0]            cmd_ila,
    output reg  [15:0]           cmd_tid,
    output reg  [7:0]            cmd_ext,
    output reg  [31:0]           cmd_addr,
    output reg  [23:0]           cmd_len,
    output reg                   ini_abort,
    input  wire                  rsp_valid,
    output wire                  rsp_ready,
    input  wire [7:0]            rsp_status,
    input  wire [3:0]            rsp_err,
    input  wire [15:0]           rsp_tid,
    input  wire [23:0]           rsp_len,
    input  wire                  rsp_abort,

    // A data mover still ends the last command's packets (DMA_PRESENT):
    // holds off START.
    input  wire                  dma_busy,

    // Command events for a data mover on the external streams (pulses).
    output wire                  ev_wr_start,   // command with write data started
    output wire                  ev_rsp_done,   // response latched
    output wire                  ev_rsp_bad,    // with ev_rsp_done: discard the reply data

    // Events.
    input  wire                  ini_stat_unexpected,
    input  wire [3:0]            ini_stat_unexpected_cause,
    input  wire                  tgt_stat_done,
    input  wire [7:0]            tgt_stat_status,
    input  wire                  tgt_stat_drop,
    input  wire [3:0]            tgt_stat_drop_cause,

    // PIO FIFOs (tie the inputs low when PIO_ENABLE = 0).
    output wire                  fifo_clr,
    output wire                  tx_push,
    output wire [31:0]           tx_wdata,
    output wire [3:0]            tx_wstrb,
    input  wire                  tx_full,
    input  wire [15:0]           tx_entries,
    input  wire [15:0]           tx_bytes,
    output wire                  rx_pop,
    input  wire                  rx_head_valid,
    input  wire [31:0]           rx_head_data,
    input  wire [2:0]            rx_head_nbytes,
    input  wire                  rx_head_last,
    input  wire [15:0]           rx_entries,
    input  wire [15:0]           rx_bytes,
    input  wire                  rx_idle
);

    localparam [31:0] CORE_ID = 32'h524D4150;   // "RMAP"
    localparam [31:0] VERSION = 32'h00010200;   // 1.2.0

    // Word indices.
    localparam [5:0] R_CORE_ID   = 6'h00;
    localparam [5:0] R_VERSION   = 6'h01;
    localparam [5:0] R_CONTROL   = 6'h02;
    localparam [5:0] R_STATUS    = 6'h03;
    localparam [5:0] R_IRQ_EN    = 6'h04;
    localparam [5:0] R_IRQ_STAT  = 6'h05;
    localparam [5:0] R_CSR_ERR   = 6'h06;
    localparam [5:0] R_TGT_CFG   = 6'h07;
    localparam [5:0] R_TIMEOUT   = 6'h08;
    localparam [5:0] R_ACTION    = 6'h09;
    localparam [5:0] R_CAP0      = 6'h0A;
    localparam [5:0] R_CAP1      = 6'h0B;
    localparam [5:0] R_TX_LEVEL  = 6'h0C;
    localparam [5:0] R_RX_LEVEL  = 6'h0D;
    localparam [5:0] R_TXDATA    = 6'h0E;
    localparam [5:0] R_RXDATA    = 6'h0F;
    localparam [5:0] R_CMD_ADDR  = 6'h10;
    localparam [5:0] R_CMD_LEN   = 6'h11;
    localparam [5:0] R_CMD_META0 = 6'h12;
    localparam [5:0] R_CMD_META1 = 6'h13;
    localparam [5:0] R_RXHEAD    = 6'h14;
    localparam [5:0] R_TGT_LAST  = 6'h15;
    localparam [5:0] R_ACT_TID   = 6'h16;
    localparam [5:0] R_DROP      = 6'h17;
    localparam [5:0] R_PATH0     = 6'h18;   // 0x60 .. 0x7C
    localparam [5:0] R_RA0       = 6'h20;   // 0x80 .. 0x88
    localparam [5:0] R_RSP_STAT  = 6'h24;
    localparam [5:0] R_RSP_TID   = 6'h25;
    localparam [5:0] R_RSP_LEN   = 6'h26;
    localparam [5:0] R_CNT0      = 6'h28;   // 0xA0 .. 0xB4

    // CSR_ERROR bits.
    localparam integer E_START  = 0;   // START rejected
    localparam integer E_DESC   = 1;   // bad descriptor at START
    localparam integer E_BUSY   = 2;   // write while busy (descriptor, TIMEOUT, FIFO_CLEAR)
    localparam integer E_TXOVF  = 3;   // TXDATA write while TX FIFO full
    localparam integer E_TXEXC  = 4;   // TXDATA bytes beyond the command length
    localparam integer E_RXUND  = 5;   // RXDATA read while RX FIFO empty
    localparam integer E_LOCKED = 6;   // TGT_CFG write while target enabled or busy
    localparam integer E_VALUE  = 7;   // reserved value / conflicting action bits
    localparam integer E_RST    = 8;   // CORE_RST set while a command is in progress

    // verilator coverage_off
    initial begin
        if (MAX_PATH < 1 || MAX_PATH > 31) begin
            $display("rmap_axil_regs: MAX_PATH must be in [1,31], got %0d", MAX_PATH);
            $finish;
        end
        if (PIO_DEPTH_LOG2 < 2 || PIO_DEPTH_LOG2 > 10) begin
            $display("rmap_axil_regs: PIO_DEPTH_LOG2 must be in [2,10], got %0d", PIO_DEPTH_LOG2);
            $finish;
        end
    end
    // verilator coverage_on

    // ------------------------------------------------------------------
    // State
    // ------------------------------------------------------------------
    reg        ini_enable;
    reg        auto_tid;
    reg [8:0]  irq_enable;
    reg        st_done, st_ini_err, st_ini_unexp, st_tgt_done, st_tgt_err, st_tgt_drop;
    reg [8:0]  csr_error;
    reg        busy;
    reg        rst_req;       // CORE_RST requested (pending or active)
    reg [24:0] tx_pushed;     // PIO bytes pushed for the pending command
    reg [23:0] tx_need;       // PIO bytes the active command takes
    reg [15:0] active_tid;
    reg [7:0]  r_status;
    reg [3:0]  r_err;
    reg        r_abort;
    reg [15:0] r_tid;
    reg [23:0] r_len;
    reg [7:0]  tgt_last;
    reg        tgt_last_valid;
    reg [3:0]  tgt_drop_why, ini_drop_why;   // last drop causes, 0 = none
    reg [31:0] cnt_ini_done, cnt_ini_err, cnt_ini_unexp;
    reg [31:0] cnt_tgt_done, cnt_tgt_drop, cnt_tgt_err;

    // AXI-Lite write channel holding registers.
    reg        aw_hold;
    reg [5:0]  aw_word;
    reg        w_hold;
    reg [31:0] w_data;
    reg [3:0]  w_strb;

    assign s_axil_awready = !aw_hold;
    assign s_axil_wready  = !w_hold;
    assign s_axil_bresp   = 2'b00;
    assign s_axil_arready = !s_axil_rvalid;
    assign s_axil_rresp   = 2'b00;

    wire wr_go = aw_hold && w_hold && !s_axil_bvalid;
    wire rd_go = s_axil_arvalid && s_axil_arready;
    wire [5:0] ar_word = s_axil_araddr[7:2];

    wire [31:0] wmask = {{8{w_strb[3]}}, {8{w_strb[2]}}, {8{w_strb[1]}}, {8{w_strb[0]}}};

    function [31:0] merge;
        input [31:0] old;
        input [31:0] data;
        input [31:0] mask;
        begin
            merge = (old & ~mask) | (data & mask);
        end
    endfunction

    // ------------------------------------------------------------------
    // Derived status
    // ------------------------------------------------------------------
    wire pio = (PIO_ENABLE != 0);
    wire rx_clear = !pio || rx_idle;
    wire quiescent = node_idle && !busy;
    wire dma_wait  = (DMA_PRESENT != 0) && dma_busy;
    wire start_ready = ini_enable && !busy && !st_done && !rst_req && rx_clear && !dma_wait;
    assign hold = rst_req;
    wire c_has_data = cmd_code[3] | (cmd_code == 4'b0111);
    wire [23:0] c_need = c_has_data ? cmd_len : 24'd0;
    wire path_ok;
    generate
        if (MAX_PATH >= 31) begin : g_path_any
            assign path_ok = 1'b1;
        end else begin : g_path_lim
            assign path_ok = (cmd_path_len <= MAX_PATH[4:0]);
        end
    endgenerate
    wire desc_ok = path_ok &&
                   (!pio || (tx_pushed <= {1'b0, c_need}));
    wire tx_space = pio && busy && !tx_full && (tx_pushed < {1'b0, tx_need});

    wire [8:0] irq_status = {tx_space, rx_head_valid && pio, |csr_error,
                             st_tgt_drop, st_tgt_err, st_tgt_done,
                             st_ini_unexp, st_ini_err, st_done};

    wire [31:0] status_word = {21'd0, dma_wait, core_rst, quiescent, ini_abort,
                               rx_head_valid && pio, tx_full && pio,
                               auth_pending, tgt_idle, start_ready,
                               st_done, busy};

    wire [31:0] cap0 = {2'b00, ADDR_WIDTH[5:0], 1'b0, VERIFY_BYTES[6:0],
                        3'b000, MAX_PATH[4:0], 4'b0000,
                        (DMA_PRESENT != 0), 1'b1, (PIO_ENABLE == 0), (PIO_ENABLE != 0)};
    wire [15:0] fifo_depth = pio ? (16'd1 << PIO_DEPTH_LOG2) : 16'd0;

    // Response mailbox: free whenever DONE is clear.
    assign rsp_ready = !st_done;
    wire rsp_take = rsp_valid && rsp_ready;
    wire rsp_bad  = (rsp_status != 8'h00) || (rsp_err != 4'h0) || rsp_abort;

    // ------------------------------------------------------------------
    // Write decode (combinational, evaluated in the commit cycle)
    // ------------------------------------------------------------------
    wire is_desc = (aw_word == R_TIMEOUT) || (aw_word == R_CMD_ADDR) ||
                   (aw_word == R_CMD_LEN) || (aw_word == R_CMD_META0) ||
                   (aw_word == R_CMD_META1) ||
                   ((aw_word >= R_PATH0) && (aw_word < R_PATH0 + 6'd8)) ||
                   ((aw_word >= R_RA0) && (aw_word < R_RA0 + 6'd3));
    wire desc_wr = wr_go && is_desc && !busy;

    wire [3:0] act = w_strb[0] ? w_data[3:0] : 4'h0;
    wire act_wr    = wr_go && (aw_word == R_ACTION);
    wire act_multi = (act[0] & act[1]) | (act[0] & act[2]) | (act[1] & act[2]);
    wire do_start  = act_wr && !act_multi && act[0] && start_ready && desc_ok;
    wire bad_start = act_wr && !act_multi && act[0] && !(start_ready && desc_ok);
    wire do_abort  = act_wr && !act_multi && act[1] && busy;
    wire do_fclr   = act_wr && !act_multi && act[2] && !busy;
    wire bad_fclr  = act_wr && !act_multi && act[2] && busy;
    // STATS_CLEAR only with an otherwise accepted ACTION.
    wire do_sclr   = act_wr && !act_multi && act[3] && !bad_start && !bad_fclr;

    assign ev_wr_start = do_start && (c_need != 24'd0);
    assign ev_rsp_done = rsp_take;
    assign ev_rsp_bad  = rsp_abort || (rsp_err[3:1] != 3'd0);

    wire [2:0] push_n = {2'b00, w_strb[0]} + {2'b00, w_strb[1]} +
                        {2'b00, w_strb[2]} + {2'b00, w_strb[3]};
    // TXDATA is ignored (no push, no error) while CORE_RST is set.
    wire tx_wr     = wr_go && (aw_word == R_TXDATA) && pio && (w_strb != 4'h0) && !rst_req;
    wire tx_over   = busy && (tx_pushed + {22'd0, push_n} > {1'b0, tx_need});
    assign tx_push  = tx_wr && !tx_full && !tx_over;
    // FIFO clear in the same cycle as the accounting reset (tx_pushed).
    assign fifo_clr = do_fclr || (rsp_take && rsp_abort);
    assign tx_wdata = w_data;
    assign tx_wstrb = w_strb;

    wire [31:0] tgt_cfg_new = merge({14'd0, auth_mode, cfg_key, cfg_tla}, w_data, wmask);
    wire cfg_wr     = wr_go && (aw_word == R_TGT_CFG);
    wire cfg_locked = tgt_enable || !tgt_idle;
    wire cfg_badval = tgt_cfg_new[17];

    wire [31:0] ctrl_new = merge({28'd0, auto_tid, tgt_enable, ini_enable, rst_req},
                                 w_data, wmask);
    wire ctrl_wr = wr_go && (aw_word == R_CONTROL);
    wire rst_bad = ctrl_wr && ctrl_new[0] && !rst_req && busy;

    // Merged write values (strobes applied).
    wire [31:0] irqen_new = merge({23'd0, irq_enable}, w_data, wmask);
    wire [31:0] tmo_new   = merge(cfg_timeout, w_data, wmask);
    wire [31:0] addr_new  = merge(cmd_addr, w_data, wmask);
    wire [31:0] len_new   = merge({8'd0, cmd_len}, w_data, wmask);
    wire [31:0] meta0_new = merge({4'd0, cmd_code, cmd_ila, cmd_key, cmd_tla}, w_data, wmask);
    wire [31:0] meta1_new = merge({1'b0, cmd_ra_words, cmd_path_len, cmd_ext, cmd_tid},
                                  w_data, wmask);
    wire [31:0] ra0_new   = merge(cmd_ra[31:0], w_data, wmask);
    wire [31:0] ra1_new   = merge(cmd_ra[63:32], w_data, wmask);
    wire [31:0] ra2_new   = merge(cmd_ra[95:64], w_data, wmask);
    wire [8:0]  w1c_mask  = w_data[8:0] & wmask[8:0];
    wire unused_bits = &{1'b0, s_axil_awaddr[1:0], s_axil_araddr[1:0],
                         tgt_cfg_new[31:18], ctrl_new[31:4], irqen_new[31:9],
                         len_new[31:24], meta0_new[31:28], meta1_new[31]};

    assign rx_pop = rd_go && (ar_word == R_RXDATA) && pio && rx_head_valid;
    wire rx_under = rd_go && (ar_word == R_RXDATA) && pio && !rx_head_valid;

    // ------------------------------------------------------------------
    // Read mux
    // ------------------------------------------------------------------
    reg [31:0] rd_mux;
    integer ri;
    always @(*) begin
        rd_mux = 32'h0;
        case (ar_word)
            R_CORE_ID:   rd_mux = CORE_ID;
            R_VERSION:   rd_mux = VERSION;
            R_CONTROL:   rd_mux = {28'd0, auto_tid, tgt_enable, ini_enable, rst_req};
            R_STATUS:    rd_mux = status_word;
            R_IRQ_EN:    rd_mux = {23'd0, irq_enable};
            R_IRQ_STAT:  rd_mux = {23'd0, irq_status};
            R_CSR_ERR:   rd_mux = {23'd0, csr_error};
            R_TGT_CFG:   rd_mux = {14'd0, auth_mode, cfg_key, cfg_tla};
            R_TIMEOUT:   rd_mux = cfg_timeout;
            R_CAP0:      rd_mux = cap0;
            R_CAP1:      rd_mux = {fifo_depth, fifo_depth};
            R_TX_LEVEL:  rd_mux = {tx_bytes, tx_entries};
            R_RX_LEVEL:  rd_mux = {rx_bytes, rx_entries};
            R_RXDATA:    rd_mux = (pio && rx_head_valid) ? rx_head_data : 32'h0;
            R_CMD_ADDR:  rd_mux = cmd_addr;
            R_CMD_LEN:   rd_mux = {8'd0, cmd_len};
            R_CMD_META0: rd_mux = {4'd0, cmd_code, cmd_ila, cmd_key, cmd_tla};
            R_CMD_META1: rd_mux = {1'b0, cmd_ra_words, cmd_path_len, cmd_ext, cmd_tid};
            R_RXHEAD:    rd_mux = (pio && rx_head_valid) ?
                                  {1'b1, 27'd0, rx_head_last, rx_head_nbytes} : 32'h0;
            R_TGT_LAST:  rd_mux = {23'd0, tgt_last_valid, tgt_last};
            R_ACT_TID:   rd_mux = {16'd0, active_tid};
            R_DROP:      rd_mux = {20'd0, ini_drop_why, 4'd0, tgt_drop_why};
            R_RA0:       rd_mux = cmd_ra[31:0];
            R_RA0 + 6'd1: rd_mux = cmd_ra[63:32];
            R_RA0 + 6'd2: rd_mux = cmd_ra[95:64];
            R_RSP_STAT:  rd_mux = {15'd0, r_abort, 4'd0, r_err, r_status};
            R_RSP_TID:   rd_mux = {16'd0, r_tid};
            R_RSP_LEN:   rd_mux = {8'd0, r_len};
            R_CNT0:      rd_mux = cnt_ini_done;
            R_CNT0 + 6'd1: rd_mux = cnt_ini_err;
            R_CNT0 + 6'd2: rd_mux = cnt_ini_unexp;
            R_CNT0 + 6'd3: rd_mux = cnt_tgt_done;
            R_CNT0 + 6'd4: rd_mux = cnt_tgt_drop;
            R_CNT0 + 6'd5: rd_mux = cnt_tgt_err;
            default:     rd_mux = 32'h0;
        endcase
        // Path bytes (only MAX_PATH implemented).
        for (ri = 0; ri < MAX_PATH; ri = ri + 1)
            if (ar_word == R_PATH0 + ri[7:2])
                rd_mux[8*(ri % 4) +: 8] = cmd_path[8*ri +: 8];
    end

    // ------------------------------------------------------------------
    // Sequential logic
    // ------------------------------------------------------------------
    integer wi;
    always @(posedge clk) begin
        if (rst) begin
            aw_hold        <= 1'b0;
            aw_word        <= 6'd0;
            w_hold         <= 1'b0;
            w_data         <= 32'h0;
            w_strb         <= 4'h0;
            s_axil_bvalid  <= 1'b0;
            s_axil_rvalid  <= 1'b0;
            s_axil_rdata   <= 32'h0;
            irq            <= 1'b0;
            core_rst       <= 1'b0;
            rst_req        <= 1'b0;
            ini_enable     <= 1'b0;
            tgt_enable     <= 1'b0;
            auto_tid       <= 1'b0;
            irq_enable     <= 9'd0;
            st_done        <= 1'b0;
            st_ini_err     <= 1'b0;
            st_ini_unexp   <= 1'b0;
            st_tgt_done    <= 1'b0;
            st_tgt_err     <= 1'b0;
            st_tgt_drop    <= 1'b0;
            csr_error      <= 9'd0;
            cfg_tla        <= 8'hFE;
            cfg_key        <= 8'h00;
            auth_mode      <= 2'd0;
            cfg_timeout    <= 32'd0;
            cmd_valid      <= 1'b0;
            cmd_path       <= {8*MAX_PATH{1'b0}};
            cmd_path_len   <= 5'd0;
            cmd_tla        <= 8'h00;
            cmd_code       <= 4'h0;
            cmd_key        <= 8'h00;
            cmd_ra         <= 96'h0;
            cmd_ra_words   <= 2'd0;
            cmd_ila        <= 8'h00;
            cmd_tid        <= 16'h0;
            cmd_ext        <= 8'h00;
            cmd_addr       <= 32'h0;
            cmd_len        <= 24'h0;
            ini_abort      <= 1'b0;
            busy           <= 1'b0;
            tx_pushed      <= 25'd0;
            tx_need        <= 24'd0;
            active_tid     <= 16'h0;
            r_status       <= 8'h00;
            r_err          <= 4'h0;
            r_abort        <= 1'b0;
            r_tid          <= 16'h0;
            r_len          <= 24'h0;
            tgt_last       <= 8'h00;
            tgt_last_valid <= 1'b0;
            tgt_drop_why   <= 4'd0;
            ini_drop_why   <= 4'd0;
            cnt_ini_done   <= 32'd0;
            cnt_ini_err    <= 32'd0;
            cnt_ini_unexp  <= 32'd0;
            cnt_tgt_done   <= 32'd0;
            cnt_tgt_drop   <= 32'd0;
            cnt_tgt_err    <= 32'd0;
        end else begin
            irq <= |(irq_status & irq_enable);

            // ---------------- AXI-Lite channels ----------------
            if (s_axil_awvalid && s_axil_awready) begin
                aw_hold <= 1'b1;
                aw_word <= s_axil_awaddr[7:2];
            end
            if (s_axil_wvalid && s_axil_wready) begin
                w_hold <= 1'b1;
                w_data <= s_axil_wdata;
                w_strb <= s_axil_wstrb;
            end
            if (wr_go) begin
                aw_hold       <= 1'b0;
                w_hold        <= 1'b0;
                s_axil_bvalid <= 1'b1;
            end
            if (s_axil_bvalid && s_axil_bready)
                s_axil_bvalid <= 1'b0;

            if (rd_go) begin
                s_axil_rdata  <= rd_mux;
                s_axil_rvalid <= 1'b1;
            end
            if (s_axil_rvalid && s_axil_rready)
                s_axil_rvalid <= 1'b0;

            // ---------------- Register writes ----------------
            if (ctrl_wr && !rst_bad) begin
                ini_enable <= ctrl_new[1];
                tgt_enable <= ctrl_new[2];
                auto_tid   <= ctrl_new[3];
                if (!ctrl_new[0]) begin
                    rst_req  <= 1'b0;
                    core_rst <= 1'b0;
                end else if (!busy)
                    rst_req <= 1'b1;
            end
            if (rst_req && !core_rst && quiescent && !(ctrl_wr && !ctrl_new[0])) begin
                core_rst  <= 1'b1;
                st_done   <= 1'b0;
                tx_pushed <= 25'd0;
            end
            if (wr_go && aw_word == R_IRQ_EN)
                irq_enable <= irqen_new[8:0];
            if (cfg_wr && !cfg_locked && !cfg_badval) begin
                cfg_tla   <= tgt_cfg_new[7:0];
                cfg_key   <= tgt_cfg_new[15:8];
                auth_mode <= tgt_cfg_new[17:16];
            end
            if (desc_wr) begin
                case (aw_word)
                    R_TIMEOUT:   cfg_timeout <= tmo_new;
                    R_CMD_ADDR:  cmd_addr    <= addr_new;
                    R_CMD_LEN:   cmd_len     <= len_new[23:0];
                    R_CMD_META0: {cmd_code, cmd_ila, cmd_key, cmd_tla} <= meta0_new[27:0];
                    R_CMD_META1: {cmd_ra_words, cmd_path_len, cmd_ext, cmd_tid} <= meta1_new[30:0];
                    R_RA0:        cmd_ra[31:0]  <= ra0_new;
                    R_RA0 + 6'd1: cmd_ra[63:32] <= ra1_new;
                    R_RA0 + 6'd2: cmd_ra[95:64] <= ra2_new;
                    default: ;
                endcase
                for (wi = 0; wi < MAX_PATH; wi = wi + 1)
                    if (aw_word == R_PATH0 + wi[7:2] && w_strb[wi % 4])
                        cmd_path[8*wi +: 8] <= w_data[8*(wi % 4) +: 8];
            end

            // ---------------- Actions ----------------
            if (do_start) begin
                busy       <= 1'b1;
                cmd_valid  <= 1'b1;
                tx_need    <= c_need;
                active_tid <= cmd_tid;
            end
            if (cmd_valid && cmd_ready) begin
                // The initiator has latched the descriptor (TID included).
                cmd_valid <= 1'b0;
                if (auto_tid)
                    cmd_tid <= cmd_tid + 16'd1;
            end
            if (do_abort)
                ini_abort <= 1'b1;
            if (do_fclr)
                tx_pushed <= 25'd0;
            if (tx_push)
                tx_pushed <= tx_pushed + {22'd0, push_n};

            // ---------------- Response ----------------
            if (rsp_take) begin
                busy      <= 1'b0;
                ini_abort <= 1'b0;
                tx_pushed <= 25'd0;
                tx_need   <= 24'd0;
                r_status  <= rsp_status;
                r_err     <= rsp_err;
                r_abort   <= rsp_abort;
                r_tid     <= rsp_tid;
                r_len     <= rsp_len;
            end

            // ---------------- Sticky events (new events win over W1C) ----
            if (wr_go && aw_word == R_IRQ_STAT) begin
                if (w_strb[0]) begin
                    if (w_data[0]) st_done      <= 1'b0;
                    if (w_data[1]) st_ini_err   <= 1'b0;
                    if (w_data[2]) st_ini_unexp <= 1'b0;
                    if (w_data[3]) st_tgt_done  <= 1'b0;
                    if (w_data[4]) st_tgt_err   <= 1'b0;
                    if (w_data[5]) st_tgt_drop  <= 1'b0;
                end
            end
            if (rsp_take) begin
                st_done <= 1'b1;
                if (rsp_bad)
                    st_ini_err <= 1'b1;
            end
            if (ini_stat_unexpected) begin
                st_ini_unexp <= 1'b1;
                ini_drop_why <= ini_stat_unexpected_cause;
            end
            if (tgt_stat_done) begin
                st_tgt_done    <= 1'b1;
                tgt_last       <= tgt_stat_status;
                tgt_last_valid <= 1'b1;
                if (tgt_stat_status != 8'h00)
                    st_tgt_err <= 1'b1;
            end
            if (tgt_stat_drop) begin
                st_tgt_drop  <= 1'b1;
                tgt_drop_why <= tgt_stat_drop_cause;
            end

            if (wr_go && aw_word == R_CSR_ERR)
                csr_error <= csr_error & ~w1c_mask;
            if (bad_start)
                csr_error[E_START] <= 1'b1;
            if (bad_start && start_ready && !desc_ok)
                csr_error[E_DESC] <= 1'b1;
            if ((wr_go && is_desc && busy) || bad_fclr)
                csr_error[E_BUSY] <= 1'b1;
            if (tx_wr && tx_full)
                csr_error[E_TXOVF] <= 1'b1;
            if (tx_wr && !tx_full && tx_over)
                csr_error[E_TXEXC] <= 1'b1;
            if (rx_under)
                csr_error[E_RXUND] <= 1'b1;
            if (cfg_wr && cfg_locked)
                csr_error[E_LOCKED] <= 1'b1;
            if ((cfg_wr && !cfg_locked && cfg_badval) || (act_wr && act_multi))
                csr_error[E_VALUE] <= 1'b1;
            if (rst_bad)
                csr_error[E_RST] <= 1'b1;

            // ---------------- Counters ----------------
            if (do_sclr) begin
                cnt_ini_done   <= {31'd0, rsp_take};
                cnt_ini_err    <= {31'd0, rsp_take && rsp_bad};
                cnt_ini_unexp  <= {31'd0, ini_stat_unexpected};
                cnt_tgt_done   <= {31'd0, tgt_stat_done};
                cnt_tgt_drop   <= {31'd0, tgt_stat_drop};
                cnt_tgt_err    <= {31'd0, tgt_stat_done && (tgt_stat_status != 8'h00)};
                if (!tgt_stat_done)
                    tgt_last_valid <= 1'b0;
                if (!tgt_stat_drop)
                    tgt_drop_why <= 4'd0;
                if (!ini_stat_unexpected)
                    ini_drop_why <= 4'd0;
            end else begin
                if (rsp_take)
                    cnt_ini_done <= cnt_ini_done + 32'd1;
                if (rsp_take && rsp_bad)
                    cnt_ini_err <= cnt_ini_err + 32'd1;
                if (ini_stat_unexpected)
                    cnt_ini_unexp <= cnt_ini_unexp + 32'd1;
                if (tgt_stat_done)
                    cnt_tgt_done <= cnt_tgt_done + 32'd1;
                if (tgt_stat_drop)
                    cnt_tgt_drop <= cnt_tgt_drop + 32'd1;
                if (tgt_stat_done && (tgt_stat_status != 8'h00))
                    cnt_tgt_err <= cnt_tgt_err + 32'd1;
            end
        end
    end

endmodule
