
`timescale 1ns / 1ps

module cic_uart_demo #(
    parameter integer CLK_FREQ  = 100_000_000,
    parameter integer BAUD_RATE = 115200
) (
    input  wire clk,
    output wire uart_tx
);

    // =========================================================
    // 1. Power-on reset
    // =========================================================
    reg [3:0] reset_count = 4'd0;

    always @(posedge clk) begin
        if (reset_count < 4'd12)
            reset_count <= reset_count + 1'b1;
    end

    wire rst_n = (reset_count == 4'd12);

    // =========================================================
    // 2. Sample clock enable: 100 MHz / 100 = 1 MHz
    // =========================================================
    reg [6:0] clk_div_count;
    reg sample_en;

    always @(posedge clk) begin
        if (!rst_n) begin
            clk_div_count <= 7'd0;
            sample_en     <= 1'b0;
        end
        else begin
            if (clk_div_count == 7'd99) begin
                clk_div_count <= 7'd0;
                sample_en     <= 1'b1;
            end
            else begin
                clk_div_count <= clk_div_count + 1'b1;
                sample_en     <= 1'b0;
            end
        end
    end

    // =========================================================
    // 3. Signal ROM: 100 Hz sine, 1 MHz sampling
    // =========================================================
    wire signed [11:0] rom_data;

    signal_rom #(
        .ADDR_WIDTH (14),
        .DATA_WIDTH (12),
        .ROM_DEPTH  (10000),
        .INIT_FILE  ("rom_sine_100Hz.mem")
    ) u_signal_rom (
        .clk       (clk),
        .rst_n     (rst_n),
        .sample_en (sample_en),
        .data_out  (rom_data)
    );

    // Align ROM data with CIC valid input
    reg sample_valid_d;

    always @(posedge clk) begin
        if (!rst_n)
            sample_valid_d <= 1'b0;
        else
            sample_valid_d <= sample_en;
    end

    // =========================================================
    // 4. CIC Decimator
    // =========================================================
    wire cic_valid_out;
    wire signed [11:0] cic_data_out;

    cic_decimator #(
        .N     (4),
        .R     (16),
        .M     (1),
        .W_IN  (12),
        .W_OUT (12)
    ) u_cic_decimator (
        .clk       (clk),
        .rst_n     (rst_n),
        .valid_in  (sample_valid_d),
        .data_in   (rom_data),
        .valid_out (cic_valid_out),
        .data_out  (cic_data_out)
    );

    // =========================================================
    // 5. Sample selector: select 1 out of every 32 CIC outputs
    // =========================================================
    reg [4:0] select_count;
    reg sample_valid;
    reg signed [11:0] sample_data;

    always @(posedge clk) begin
        if (!rst_n) begin
            select_count <= 5'd0;
            sample_valid <= 1'b0;
            sample_data  <= 12'sd0;
        end
        else begin
            // Default: one-clock pulse
            sample_valid <= 1'b0;

            // Count only valid CIC output samples
            if (cic_valid_out) begin
                if (select_count == 5'd31) begin
                    select_count <= 5'd0;
                    sample_data  <= cic_data_out;
                    sample_valid <= 1'b1;
                end
                else begin
                    select_count <= select_count + 1'b1;
                end
            end
        end
    end

    // =========================================================
    // 6. UART Packet Formatter and Transmitter
    // =========================================================
    wire packet_busy;
    wire sample_overrun;

    uart_packet_tx #(
        .CLK_FREQ  (CLK_FREQ),
        .BAUD_RATE (BAUD_RATE)
    ) u_uart_packet_tx (
        .clk            (clk),
        .rst_n          (rst_n),

        .sample_valid   (sample_valid),
        .sample_data    (sample_data),

        .uart_tx        (uart_tx),
        .packet_busy    (packet_busy),
        .sample_overrun (sample_overrun)
    );

endmodule
