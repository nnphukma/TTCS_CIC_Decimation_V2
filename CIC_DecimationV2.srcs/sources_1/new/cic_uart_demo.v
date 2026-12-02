
module cic_uart_demo (
    input  wire clk,
    output wire uart_tx
);

    // Temporary UART idle state.
    // Will be replaced by UART transmitter logic.
    assign uart_tx = 1'b1;

endmodule
