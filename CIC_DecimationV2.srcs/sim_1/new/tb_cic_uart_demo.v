`timescale 1ns / 1ps

module tb_cic_uart_demo;

localparam ROM_DEPTH          = 10000;
    localparam NUM_OUTPUT         = 625;
    localparam NUM_SELECTED       = 19;
    localparam SELECT_PERIOD_CLKS = 51200;
    localparam CLK_PERIOD         = 10.0;

reg clk;
    wire uart_tx;

    reg signed [11:0] expected_rom [0:ROM_DEPTH-1];

integer input_count;
    integer output_count;
    integer selected_count;
    integer cycle_count;
    integer last_sample_cycle;

// DUT
    cic_uart_demo dut (
        .clk     (clk),
        .uart_tx (uart_tx)
    );

// 100 MHz clock
    initial begin
        clk = 1'b0;
        forever #(CLK_PERIOD / 2) clk = ~clk;
    end

// Load expected ROM data
    initial begin
        $readmemh("rom_sine_100Hz.mem", expected_rom);
    end

// Initialize counters
    initial begin
        input_count       = 0;
        output_count      = 0;
        selected_count    = 0;
        cycle_count       = 0;
        last_sample_cycle = 0;
    end

// =========================================================
    // Monitor
    // =========================================================
    always @(negedge clk) begin
        if (dut.rst_n) begin

            cycle_count = cycle_count + 1;

// Check first 10,000 ROM samples only
            if (dut.sample_valid_d && input_count< ROM_DEPTH) begin

if (dut.rom_data !== expected_rom[input_count]) begin
                    $display("[FAIL] ROM mismatch at sample %0d",
                             input_count);
                    $display("Expected = 0x%03h, Got = 0x%03h",
                             expected_rom[input_count], dut.rom_data);
                    $fatal(1, "ROM data mismatch");
                end

                if (input_count <8) begin
                    $display("INPUT[%0d] = %0d",
                             input_count, $signed(dut.rom_data));
                end

input_count = input_count + 1;
            end

// Count CIC output samples
            if (dut.cic_valid_out) begin

if ((^dut.cic_data_out) === 1'bx) begin
                    $display("[FAIL] X/Z detected at CIC output");
                    $fatal(1, "Invalid CIC output");
                end

                if (output_count <8) begin
                    $display("OUTPUT[%0d] = %0d (0x%03h)",
                             output_count,
                             $signed(dut.cic_data_out),
                             dut.cic_data_out);
                end

output_count = output_count + 1;
            end

// Check selected samples
            if (dut.sample_valid) begin

if ((^dut.sample_data) === 1'bx) begin
                    $display("[FAIL] X/Z detected at selected sample");
                    $fatal(1, "Invalid selected sample");
                end

if (selected_count > 0) begin
                    if ((cycle_count - last_sample_cycle)
                        != SELECT_PERIOD_CLKS) begin

$display("[FAIL] Incorrect sample interval");
                        $display("Expected clock cycles: %0d",
                                 SELECT_PERIOD_CLKS);
                        $display("Actual clock cycles  : %0d",
                                 cycle_count - last_sample_cycle);

$fatal(1, "Sample interval mismatch");
                    end
                end

                if (selected_count <8) begin
                    $display("SELECTED[%0d] = %0d (0x%03h)",
                             selected_count,
                             $signed(dut.sample_data),
                             dut.sample_data);
                end

last_sample_cycle = cycle_count;
                selected_count = selected_count + 1;
            end

// UART must remain idle HIGH at this stage
            if (uart_tx !== 1'b1) begin
                $display("[FAIL] UART TX is not idle HIGH");
                $fatal(1, "UART idle check failed");
            end
        end
    end

// =========================================================
    // Main test sequence
    // =========================================================
    initial begin
        wait (dut.rst_n == 1'b1);

// Wait until all 10,000 ROM samples are checked
        wait (input_count == ROM_DEPTH);

// Allow CIC and selector pipeline to finish
        repeat (1000) @(negedge clk);

// Final report
        $display("");
        $display("================================================");
        $display("ROM to CIC to Sample Selector Integration Test");
        $display("================================================");
        $display("Expected ROM samples    : %0d", ROM_DEPTH);
        $display("Received ROM samples    : %0d", input_count);
        $display("Expected CIC outputs    : %0d", NUM_OUTPUT);
        $display("Received CIC outputs    : %0d", output_count);
        $display("Expected selected       : %0d", NUM_SELECTED);
        $display("Received selected      : %0d", selected_count);
        $display("Expected sample interval: %0d clocks",
                 SELECT_PERIOD_CLKS);

if ((input_count != ROM_DEPTH) ||
            (output_count != NUM_OUTPUT) ||
            (selected_count != NUM_SELECTED)) begin

$display("RESULT: FAIL - Sample selector integration");
            $fatal(1, "Integration test failed");

end
        else begin

$display("-----------------------------------------------");
            $display("RESULT: PASS - Sample selector integration");
            $display("================================================");

$finish;
        end
    end

// Simulation timeout
    initial begin
        #20_000_000;
        $display("[FAIL] Simulation timeout");
        $fatal(1, "Simulation timeout");
    end

endmodule