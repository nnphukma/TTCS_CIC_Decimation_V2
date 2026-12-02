
`timescale 1ns / 1ps

module uart_test_top (
    input  wire clk,
    output wire uart_tx
);

    localparam CLK_FREQ = 100_000_000;
    localparam MSG_LEN  = 11;

    localparam WAIT_START = 3'd0;
    localparam SEND_BYTE  = 3'd1;
    localparam WAIT_BUSY  = 3'd2;
    localparam WAIT_DONE  = 3'd3;

    // ---------------------------------------------------------
    // Power-on reset
    // ---------------------------------------------------------
    reg [3:0] reset_count = 4'd0;

    always @(posedge clk) begin
        if (reset_count < 4'd12)
            reset_count <= reset_count + 1'b1;
    end

    wire rst_n = (reset_count == 4'd12);

    // ---------------------------------------------------------
    // UART TX
    // ---------------------------------------------------------
    reg        tx_start;
    reg [7:0]  tx_data;
    wire       tx_busy;

    uart_tx #(
        .CLK_FREQ  (CLK_FREQ),
        .BAUD_RATE (115200)
    ) u_uart_tx (
        .clk      (clk),
        .rst_n    (rst_n),
        .tx_start (tx_start),
        .tx_data  (tx_data),
        .tx       (uart_tx),
        .tx_busy  (tx_busy)
    );

    // ---------------------------------------------------------
    // Test message: UART_TEST + CR + LF
    // ---------------------------------------------------------
    reg [3:0] msg_index;

    function [7:0] message_byte;
        input [3:0] index;
        begin
            case (index)
                0:  message_byte = "U";
                1:  message_byte = "A";
                2:  message_byte = "R";
                3:  message_byte = "T";
                4:  message_byte = "_";
                5:  message_byte = "T";
                6:  message_byte = "E";
                7:  message_byte = "S";
                8:  message_byte = "T";
                9:  message_byte = 8'h0D;
                10: message_byte = 8'h0A;
                default: message_byte = 8'h00;
            endcase
        end
    endfunction

    // ---------------------------------------------------------
    // One-second interval
    // ---------------------------------------------------------
    reg [26:0] delay_count;
    reg [2:0] state;

    always @(posedge clk) begin
        if (!rst_n) begin
            tx_start    <= 1'b0;
            tx_data     <= 8'd0;
            msg_index   <= 4'd0;
            delay_count <= 27'd0;
            state       <= WAIT_START;
        end
        else begin
            tx_start <= 1'b0;

            case (state)

                WAIT_START: begin
                    if (delay_count == CLK_FREQ - 1) begin
                        delay_count <= 0;
                        msg_index   <= 0;
                        state       <= SEND_BYTE;
                    end
                    else begin
                        delay_count <= delay_count + 1'b1;
                    end
                end

                SEND_BYTE: begin
                    tx_data  <= message_byte(msg_index);
                    tx_start <= 1'b1;
                    state    <= WAIT_BUSY;
                end

                WAIT_BUSY: begin
                    if (tx_busy)
                        state <= WAIT_DONE;
                end

                WAIT_DONE: begin
                    if (!tx_busy) begin
                        if (msg_index == MSG_LEN - 1) begin
                            delay_count <= 0;
                            state <= WAIT_START;
                        end
                        else begin
                            msg_index <= msg_index + 1'b1;
                            state <= SEND_BYTE;
                        end
                    end
                end

                default: begin
                    state <= WAIT_START;
                end

            endcase
        end
    end

endmodule
