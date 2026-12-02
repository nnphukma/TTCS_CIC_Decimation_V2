`timescale 1ns / 1ps

module uart_tx #(
    parameter CLK_FREQ  = 100_000_000,
    parameter BAUD_RATE = 115200
)(
    input  wire       clk,
    input  wire       rst_n,
    input  wire       tx_start,
    input  wire [7:0] tx_data,
    output reg        tx,
    output reg        tx_busy
);

    // 100 MHz / 115200 baud = 868 clocks per bit
    localparam CLKS_PER_BIT = CLK_FREQ / BAUD_RATE;
    localparam CNT_WIDTH = $clog2(CLKS_PER_BIT);

    localparam IDLE  = 2'd0;
    localparam START = 2'd1;
    localparam DATA  = 2'd2;
    localparam STOP  = 2'd3;

    reg [1:0] state;
    reg [CNT_WIDTH-1:0] baud_count;
    reg [2:0] bit_index;
    reg [7:0] tx_shift;

    always @(posedge clk) begin
        if (!rst_n) begin
            state      <= IDLE;
            baud_count <= 0;
            bit_index  <= 0;
            tx_shift   <= 8'd0;
            tx         <= 1'b1;
            tx_busy    <= 1'b0;
        end
        else begin
            case (state)

                IDLE: begin
                    tx         <= 1'b1;
                    tx_busy    <= 1'b0;
                    baud_count <= 0;
                    bit_index  <= 0;

                    if (tx_start) begin
                        tx_shift   <= tx_data;
                        tx         <= 1'b0;
                        tx_busy    <= 1'b1;
                        state      <= START;
                    end
                end

                START: begin
                    if (baud_count == CLKS_PER_BIT - 1) begin
                        baud_count <= 0;
                        bit_index  <= 0;
                        tx         <= tx_shift[0];
                        state      <= DATA;
                    end
                    else begin
                        baud_count <= baud_count + 1'b1;
                    end
                end

                DATA: begin
                    if (baud_count == CLKS_PER_BIT - 1) begin
                        baud_count <= 0;

                        if (bit_index == 3'd7) begin
                            tx    <= 1'b1;
                            state <= STOP;
                        end
                        else begin
                            tx_shift  <= {1'b0, tx_shift[7:1]};
                            bit_index <= bit_index + 1'b1;
                            tx        <= tx_shift[1];
                        end
                    end
                    else begin
                        baud_count <= baud_count + 1'b1;
                    end
                end

                STOP: begin
                    tx <= 1'b1;

                    if (baud_count == CLKS_PER_BIT - 1) begin
                        baud_count <= 0;
                        tx_busy    <= 1'b0;
                        state      <= IDLE;
                    end
                    else begin
                        baud_count <= baud_count + 1'b1;
                    end
                end

                default: begin
                    state      <= IDLE;
                    tx         <= 1'b1;
                    tx_busy    <= 1'b0;
                    baud_count <= 0;
                end

            endcase
        end
    end

endmodule