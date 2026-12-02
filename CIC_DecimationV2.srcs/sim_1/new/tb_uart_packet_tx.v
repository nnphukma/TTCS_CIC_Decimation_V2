
`timescale 1ns / 1ps

module tb_uart_packet_tx;

    reg clk;
    reg rst_n;
    reg sample_valid;
    reg signed [11:0] sample_data;

    wire uart_tx;
    wire packet_busy;
    wire sample_overrun;

    integer errors;

    localparam integer CLK_FREQ  = 100_000_000;
    localparam integer BAUD_RATE = 1_000_000;
    localparam integer CLKS_PER_BIT = CLK_FREQ / BAUD_RATE;
    localparam integer BIT_TIME = CLKS_PER_BIT * 10;

    uart_packet_tx #(
        .CLK_FREQ  (CLK_FREQ),
        .BAUD_RATE (BAUD_RATE)
    ) dut (
        .clk            (clk),
        .rst_n          (rst_n),
        .sample_valid   (sample_valid),
        .sample_data    (sample_data),
        .uart_tx        (uart_tx),
        .packet_busy    (packet_busy),
        .sample_overrun (sample_overrun)
    );

    // 100 MHz clock
    initial clk = 1'b0;
    always #5 clk = ~clk;

    // Decode and verify one UART byte, LSB first
    task check_uart_byte;
        input [7:0] expected;
        reg [7:0] received;
        integer i;
        begin
            // Wait for start bit
            @(negedge uart_tx);

            // Sample at the center of start bit
            #(CLKS_PER_BIT * 10 / 2);

            if (uart_tx !== 1'b0) begin
                $display("[FAIL] Invalid start bit");
                errors = errors + 1;
            end

            // Sample 8 data bits
            for (i = 0; i < 8; i = i + 1) begin
                #(CLKS_PER_BIT * 10);
                received[i] = uart_tx;
            end

            // Sample stop bit
            #(CLKS_PER_BIT * 10);

            if (uart_tx !== 1'b1) begin
                $display("[FAIL] Invalid stop bit");
                errors = errors + 1;
            end

            if (received !== expected) begin
                $display("[FAIL] Expected 0x%02X, received 0x%02X",
                         expected, received);
                errors = errors + 1;
            end
            else begin
                $display("[PASS] Received byte: 0x%02X", received);
            end
        end
    endtask

    task send_sample;
        input signed [11:0] value;
        begin
            @(negedge clk);
            sample_data  = value;
            sample_valid = 1'b1;

            @(negedge clk);
            sample_valid = 1'b0;
        end
    endtask

    initial begin
        rst_n        = 1'b0;
        sample_valid = 1'b0;
        sample_data  = 12'sd0;
        errors       = 0;

        repeat (20) @(negedge clk);
        rst_n = 1'b1;

        // --------------------------------------------------------
        // Packet 1: +297 = 0x0129
        // Expected: A5 5A 29 01 D7
        // --------------------------------------------------------
        $display("----------------------------------------");
        $display("Test packet 1: sample = +297");

        send_sample(12'sd297);

        check_uart_byte(8'hA5);
        check_uart_byte(8'h5A);
        check_uart_byte(8'h29);
        check_uart_byte(8'h01);
        check_uart_byte(8'hD7);

        wait (packet_busy == 1'b0);
        repeat (20) @(negedge clk);

        // --------------------------------------------------------
        // Packet 2: -100 = 0xFF9C
        // Expected: A5 5A 9C FF 9C
        // --------------------------------------------------------
        $display("----------------------------------------");
        $display("Test packet 2: sample = -100");

        send_sample(-12'sd100);

        check_uart_byte(8'hA5);
        check_uart_byte(8'h5A);
        check_uart_byte(8'h9C);
        check_uart_byte(8'hFF);
        check_uart_byte(8'h9C);

        wait (packet_busy == 1'b0);

        repeat (20) @(negedge clk);

        if (sample_overrun !== 1'b0) begin
            $display("[FAIL] Unexpected sample overrun");
            errors = errors + 1;
        end

        $display("----------------------------------------");

        if (errors == 0)
            $display("RESULT: PASS - UART Packet Formatter");
        else
            $display("RESULT: FAIL - %0d error(s)", errors);

        $display("----------------------------------------");
        $finish;
    end

    // Simulation timeout
    initial begin
        #(BIT_TIME * 30 * 10);
        $display("[FAIL] Simulation timeout");
        $finish;
    end

endmodule
