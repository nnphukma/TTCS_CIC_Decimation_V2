
`timescale 1ns / 1ps

module tb_cic_uart_full_chain;

    localparam integer ROM_DEPTH    = 10000;
    localparam integer NUM_OUTPUT   = 625;
    localparam integer NUM_SELECTED = 19;
    localparam integer NUM_BYTES    = 95;

    localparam integer CLK_PERIOD_NS = 10;
    localparam integer BIT_PERIOD_NS = 8680; // 115200 baud

    reg clk;
    wire uart_tx;

    integer input_count;
    integer output_count;
    integer selected_count;
    integer overrun_count;
    integer byte_count;
    integer packet_count;

    // Snapshot counters at the end of 10,000 input samples
    integer input_count_snapshot;
    integer output_count_snapshot;

    reg [7:0] packet [0:4];
    reg [7:0] received_byte;
    integer byte_index;

    // ---------------------------------------------------------
    // DUT
    // ---------------------------------------------------------
    cic_uart_demo #(
        .CLK_FREQ  (100_000_000),
        .BAUD_RATE (115200)
    ) dut (
        .clk     (clk),
        .uart_tx (uart_tx)
    );

    // ---------------------------------------------------------
    // 100 MHz clock
    // ---------------------------------------------------------
    initial begin
        clk = 1'b0;
        forever #(CLK_PERIOD_NS / 2) clk = ~clk;
    end

    // ---------------------------------------------------------
    // Initialize counters
    // ---------------------------------------------------------
    initial begin
        input_count           = 0;
        output_count          = 0;
        selected_count        = 0;
        overrun_count         = 0;
        byte_count            = 0;
        packet_count          = 0;
        byte_index            = 0;

        input_count_snapshot  = 0;
        output_count_snapshot = 0;
    end

    // ---------------------------------------------------------
    // Monitor the internal data path
    // ---------------------------------------------------------
    always @(negedge clk) begin
        if (dut.rst_n) begin

            if (dut.sample_valid_d)
                input_count = input_count + 1;

            if (dut.cic_valid_out)
                output_count = output_count + 1;

            if (dut.sample_valid)
                selected_count = selected_count + 1;

            if (dut.sample_overrun)
                overrun_count = overrun_count + 1;

        end
    end

    // ---------------------------------------------------------
    // UART receiver: 8 data bits, no parity, 1 stop bit
    // ---------------------------------------------------------
    task receive_byte;
        output reg [7:0] data;
        integer bit_number;
        begin
            // Wait for start bit
            @(negedge uart_tx);

            // Sample at the center of the start bit
            #(BIT_PERIOD_NS / 2);

            if (uart_tx !== 1'b0) begin
                $display("[FAIL] Invalid UART start bit");
                $fatal(1, "UART start bit error");
            end

            // Receive 8 data bits, LSB first
            for (bit_number = 0; bit_number < 8;
                 bit_number = bit_number + 1) begin

                #BIT_PERIOD_NS;
                data[bit_number] = uart_tx;
            end

            // Check stop bit
            #BIT_PERIOD_NS;

            if (uart_tx !== 1'b1) begin
                $display("[FAIL] Invalid UART stop bit");
                $fatal(1, "UART stop bit error");
            end
        end
    endtask

    // ---------------------------------------------------------
    // Receive and verify all UART packets
    // ---------------------------------------------------------
    initial begin
        wait (dut.rst_n == 1'b1);

        forever begin
            receive_byte(received_byte);

            packet[byte_index] = received_byte;
            byte_count = byte_count + 1;

            if (byte_index == 4) begin

                // Check packet header
                if ((packet[0] !== 8'hA5) ||
                    (packet[1] !== 8'h5A)) begin

                    $display("[FAIL] Invalid packet header");
                    $display("Header = %02h %02h",
                             packet[0], packet[1]);
                    $fatal(1, "Packet header error");
                end

                // Check XOR checksum
                if (packet[4] !==
                    (packet[0] ^ packet[1] ^
                     packet[2] ^ packet[3])) begin

                    $display("[FAIL] Checksum mismatch");
                    $display("Received checksum = 0x%02h",
                             packet[4]);
                    $fatal(1, "Packet checksum error");
                end

                // Check 12-bit to 16-bit sign extension
                if (packet[3][7:4] !==
                    {4{packet[3][3]}}) begin

                    $display("[FAIL] Invalid sign extension");
                    $display("Payload = %02h %02h",
                             packet[3], packet[2]);
                    $fatal(1, "Sign extension error");
                end

                packet_count = packet_count + 1;

                if (packet_count <= 8) begin
                    $display(
                        "[PASS] Packet[%0d]: %02h %02h %02h %02h %02h",
                        packet_count - 1,
                        packet[0], packet[1], packet[2],
                        packet[3], packet[4]
                    );
                end

                byte_index = 0;
            end
            else begin
                byte_index = byte_index + 1;
            end
        end
    end

    // ---------------------------------------------------------
    // Main test sequence
    // ---------------------------------------------------------
    initial begin
        wait (dut.rst_n == 1'b1);

        // Wait until all 10,000 input samples are counted
        wait (input_count == ROM_DEPTH);
        
        // Wait until CIC processes all 625 output samples
        wait (output_count == NUM_OUTPUT);
        
        // Allow counters to settle
        repeat (2) @(negedge clk);
        
        // Capture statistics
        input_count_snapshot  = input_count;
        output_count_snapshot = output_count;

        // Wait until all 19 selected samples are transmitted
        wait (packet_count == NUM_SELECTED);

        // Allow final counters to settle
        repeat (5) @(negedge clk);

        $display("");
        $display("================================================");
        $display("Full-chain ROM to UART Integration Test");
        $display("================================================");

        $display("Expected ROM samples : %0d", ROM_DEPTH);
        $display("Received ROM samples : %0d",
                 input_count_snapshot);

        $display("Expected CIC outputs : %0d", NUM_OUTPUT);
        $display("Received CIC outputs : %0d",
                 output_count_snapshot);

        $display("Expected samples     : %0d", NUM_SELECTED);
        $display("Selected samples     : %0d", selected_count);

        $display("Expected UART bytes  : %0d", NUM_BYTES);
        $display("Received UART bytes  : %0d", byte_count);

        $display("Received packets     : %0d", packet_count);
        $display("Sample overruns      : %0d", overrun_count);

        if ((input_count_snapshot  != ROM_DEPTH)    ||
            (output_count_snapshot != NUM_OUTPUT)   ||
            (selected_count        != NUM_SELECTED) ||
            (byte_count             != NUM_BYTES)    ||
            (packet_count           != NUM_SELECTED) ||
            (overrun_count          != 0)) begin

            $display("");
            $display("RESULT: FAIL - Full-chain integration");
            $fatal(1, "Full-chain test failed");
        end
        else begin
            $display("");
            $display("RESULT: PASS - Full-chain integration");
            $display("================================================");
            $finish;
        end
    end

    // ---------------------------------------------------------
    // Simulation timeout
    // ---------------------------------------------------------
    initial begin
        #20_000_000;

        $display("[FAIL] Simulation timeout");
        $fatal(1, "Full-chain simulation timeout");
    end

endmodule
