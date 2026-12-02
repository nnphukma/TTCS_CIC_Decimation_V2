
module signal_rom #(
    parameter ADDR_WIDTH = 14,
    parameter DATA_WIDTH = 12,
    parameter ROM_DEPTH  = 10000,
    parameter INIT_FILE  = "stimulus_sine.mem"
) (
    input  wire clk,
    input  wire rst_n,
    input  wire sample_en,

    output wire signed [DATA_WIDTH-1:0] data_out
);

    // ROM memory
    reg signed [DATA_WIDTH-1:0] rom [0:ROM_DEPTH-1];

    // ROM address
    reg [ADDR_WIDTH-1:0] addr;

    // Registered ROM output
    reg signed [DATA_WIDTH-1:0] data_reg;

    assign data_out = data_reg;

    // Load initialization data
    initial begin
        $readmemh(INIT_FILE, rom);
    end

    // Sequential ROM read
    always @(posedge clk) begin
        if (!rst_n) begin
            addr     <= 0;
            data_reg <= 0;
        end
        else if (sample_en) begin
            data_reg <= rom[addr];

            if (addr == ROM_DEPTH - 1)
                addr <= 0;
            else
                addr <= addr + 1'b1;
        end
    end

endmodule
