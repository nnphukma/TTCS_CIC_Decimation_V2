`timescale 1ns / 1ps

module tb_uart_tx;

    localparam CLK_PERIOD   = 10;
    localparam CLK_FREQ     = 100_000_000;
    localparam BAUD_RATE    = 1_000_000;
    localparam CLKS_PER_BIT = CLK_FREQ / BAUD_RATE;

    reg clk;
    reg rst_n;
    reg tx_start;
    reg [7:0] tx_data;

    wire tx;
    wire tx_busy;

    integer bit_index;

    uart_tx #(
        .CLK_FREQ  (CLK_FREQ),
        .BAUD_RATE (BAUD_RATE)
    ) dut (
        .clk      (clk),
        .rst_n    (rst_n),
        .tx_start (tx_start),
        .tx_data  (tx_data),
        .tx       (tx),
        .tx_busy  (tx_busy)
    );

    // 100 MHz clock
    initial begin
        clk = 1'b0;
        forever #(CLK_PERIOD / 2) clk = ~clk;
    end

    // Send one byte to DUT
    task send_byte;
        input [7:0] data;
        begin
            @(negedge clk);
            tx_data  = data;
            tx_start = 1'b1;

            @(negedge clk);
            tx_start = 1'b0;

            wait (tx_busy == 1'b1);
            wait (tx_busy == 1'b0);
        end
    endtask

    // Receive and verify one UART frame
    task check_frame;
        input [7:0] expected;
        reg [7:0] received;
        begin
            // Wait for start bit falling edge
            @(negedge tx);

            // Check center of start bit
            #(CLKS_PER_BIT * CLK_PERIOD / 2);

            if (tx !== 1'b0) begin
                $display("[FAIL] Invalid start bit");
                $fatal(1);
            end

            // Move to center of data bit 0
            #(CLKS_PER_BIT * CLK_PERIOD);

            // Read 8 data bits, LSB first
            received = 8'd0;

            for (bit_index = 0; bit_index < 8; bit_index = bit_index + 1) begin
                received[bit_index] = tx;
                if (bit_index < 7)
                #(CLKS_PER_BIT * CLK_PERIOD);
            end
    
            // Move to center of stop bit
            #(CLKS_PER_BIT * CLK_PERIOD);
            
            if (tx !== 1'b1) begin
                $display("[FAIL] Invalid stop bit");
                $fatal(1);
            end
    
            if (received !== expected) begin
                $display("[FAIL] Data mismatch");
                $display("Expected: 0x%02h", expected);
                $display("Received: 0x%02h", received);
                $fatal(1);
            end
    
            $display("[PASS] Received byte: 0x%02h", received);
        end 
    endtask
    
    // Main test
    initial begin
    rst_n    = 1'b0;
    tx_start = 1'b0;
    tx_data  = 8'd0;
    
    repeat (5) @(negedge clk);
    rst_n = 1'b1;
    
    repeat (5) @(negedge clk);
    
    $display("==================================");
    $display("UART TX Test");
    $display("==================================");
    
    fork
    begin
    send_byte(8'h55);
    send_byte(8'hA3);
    send_byte(8'h00);
    send_byte(8'hFF);
    end
    
    begin
    check_frame(8'h55);
    check_frame(8'hA3);
    check_frame(8'h00);
    check_frame(8'hFF);
    end
    join
    
    $display("----------------------------------");
    $display("RESULT: PASS - UART TX");
    $display("==================================");
    
    $finish;
    end
    
    // Timeout
    initial begin
    #500_000;
    $display("[FAIL] Simulation timeout");
    $fatal(1);
    end
    
    endmodule
