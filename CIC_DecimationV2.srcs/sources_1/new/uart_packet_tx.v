
module uart_packet_tx #(
    parameter integer CLK_FREQ  = 100_000_000,
    parameter integer BAUD_RATE = 115200
)(
    input  wire              clk,
    input  wire              rst_n,

    input  wire              sample_valid,
    input  wire signed [11:0] sample_data,

    output wire              uart_tx,
    output reg               packet_busy,
    output reg               sample_overrun
);

    // ------------------------------------------------------------
    // UART TX interface
    // ------------------------------------------------------------
    reg        uart_start;
    reg [7:0]  uart_data;
    wire       uart_busy;

    uart_tx #(
        .CLK_FREQ  (CLK_FREQ),
        .BAUD_RATE (BAUD_RATE)
    ) uart_tx_inst (
        .clk      (clk),
        .rst_n    (rst_n),
        .tx_start (uart_start),
        .tx_data  (uart_data),
        .tx       (uart_tx),
        .tx_busy  (uart_busy)
    );

    // ------------------------------------------------------------
    // Packet format:
    // [0] 0xA5
    // [1] 0x5A
    // [2] sample[7:0]
    // [3] sample[15:8], sign-extended from 12 bits
    // [4] XOR checksum of bytes [0] through [3]
    // ------------------------------------------------------------
    reg [7:0] packet_mem [0:4];
    reg [2:0] byte_index;

    localparam [2:0]
        IDLE            = 3'd0,
        SEND_BYTE       = 3'd1,
        WAIT_BUSY_HIGH  = 3'd2,
        WAIT_BUSY_LOW   = 3'd3;

    reg [2:0] state;

    wire signed [15:0] sample_extended;
    assign sample_extended = {{4{sample_data[11]}}, sample_data};

    wire [7:0] checksum;
    assign checksum = 8'hA5 ^ 8'h5A ^
                      sample_extended[7:0] ^
                      sample_extended[15:8];

    always @(posedge clk) begin
        if (!rst_n) begin
            state          <= IDLE;
            byte_index     <= 3'd0;
            uart_start     <= 1'b0;
            uart_data      <= 8'd0;
            packet_busy    <= 1'b0;
            sample_overrun <= 1'b0;
        end
        else begin
            // Default values
            uart_start     <= 1'b0;
            sample_overrun <= 1'b0;

            case (state)

                IDLE: begin
                    packet_busy <= 1'b0;

                    if (sample_valid) begin
                        packet_mem[0] <= 8'hA5;
                        packet_mem[1] <= 8'h5A;
                        packet_mem[2] <= sample_extended[7:0];
                        packet_mem[3] <= sample_extended[15:8];
                        packet_mem[4] <= checksum;

                        byte_index  <= 3'd0;
                        packet_busy <= 1'b1;
                        state       <= SEND_BYTE;
                    end
                end

                SEND_BYTE: begin
                    if (!uart_busy) begin
                        uart_data  <= packet_mem[byte_index];
                        uart_start <= 1'b1;
                        state      <= WAIT_BUSY_HIGH;
                    end
                end

                WAIT_BUSY_HIGH: begin
                    if (uart_busy)
                        state <= WAIT_BUSY_LOW;
                end

                WAIT_BUSY_LOW: begin
                    if (!uart_busy) begin
                        if (byte_index == 3'd4) begin
                            packet_busy <= 1'b0;
                            state       <= IDLE;
                        end
                        else begin
                            byte_index <= byte_index + 1'b1;
                            state      <= SEND_BYTE;
                        end
                    end
                end

                default: begin
                    state       <= IDLE;
                    packet_busy <= 1'b0;
                end
            endcase

            // A sample arriving while a packet is being sent is not queued.
            if (sample_valid && packet_busy)
                sample_overrun <= 1'b1;
        end
    end

endmodule
