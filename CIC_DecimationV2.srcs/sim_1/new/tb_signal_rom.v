
`timescale 1ns / 1ps

module tb_signal_rom;

    localparam integer ROM_DEPTH  = 10000;
    localparam real    CLK_PERIOD = 10.0;

    reg clk;
    reg rst_n;
    reg sample_en;

    wire signed [11:0] data_out;

    integer i;
    reg signed [11:0] first_sample;

    // DUT: Signal ROM
    signal_rom #(
        .ADDR_WIDTH (14),
        .DATA_WIDTH (12),
        .ROM_DEPTH  (ROM_DEPTH),
        .INIT_FILE  ("rom_sine_100Hz.mem")
    ) dut (
        .clk       (clk),
        .rst_n     (rst_n),
        .sample_en (sample_en),
        .data_out  (data_out)
    );

    // 100 MHz clock
    initial clk = 1'b0;
    always #(CLK_PERIOD / 2.0) clk = ~clk;

    initial begin
        rst_n       = 1'b0;
        sample_en   = 1'b0;
        first_sample = 12'sd0;

        // Reset
        repeat (5) @(negedge clk);
        rst_n = 1'b1;

        // Read all 10,000 ROM addresses
        for (i = 0; i < ROM_DEPTH; i = i + 1) begin

            @(negedge clk);
            sample_en = 1'b1;

            @(negedge clk);
            #1;
            sample_en = 1'b0;

            // Check for unknown data
            if (^data_out === 1'bx) begin
                $display("[FAIL] ROM data contains X/Z at address %0d", i);
                $fatal(1);
            end

            // First sample should be zero
            if (i == 0) begin
                first_sample = data_out;

                if (data_out !== 12'sd0) begin
                    $display("[FAIL] First ROM sample is not zero: %0d", data_out);
                    $fatal(1);
                end
            end

            // Display first 8 samples
            if (i < 8)
                $display("ROM[%0d] = %0d (0x%03X)",
                         i, $signed(data_out), data_out);
        end

        // Check ROM address wrap-around
        @(negedge clk);
        sample_en = 1'b1;

        @(negedge clk);
        #1;
        sample_en = 1'b0;

        if (data_out !== first_sample) begin
            $display("[FAIL] ROM wrap-around error!");
            $display("Expected: %0d, Got: %0d",
                     first_sample, $signed(data_out));
            $fatal(1);
        end

        $display("-----------------------------------------");
        $display("ROM samples checked : %0d", ROM_DEPTH);
        $display("First sample        : %0d", first_sample);
        $display("Wrap-around         : PASS");
        $display("RESULT: PASS - Signal ROM");
        $display("-----------------------------------------");

        $finish;
    end

    // Simulation timeout
    initial begin
        #1_000_000;
        $display("[FAIL] Simulation timeout!");
        $fatal(1);
    end

endmodule
