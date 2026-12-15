
## ============================================================================
## Arty A7-35T - CIC UART Demo
## FPGA: XC7A35TICSG324-1L
## Clock: 100 MHz
## ============================================================================
## FPGA Configuration Bank Voltage
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
## 1. System Clock - 100 MHz
set_property -dict { PACKAGE_PIN E3 IOSTANDARD LVCMOS33 } [get_ports { clk }]
create_clock -add -name sys_clk -period 10.000 -waveform {0 5} [get_ports { clk }]

## 2. USB-UART TX - FPGA transmit to PC
## Arty A7-35T: D10
set_property -dict { PACKAGE_PIN D10 IOSTANDARD LVCMOS33 } [get_ports { uart_tx }]

## 3. Optional: BTN0 for manual reset
## BTN0: D9
#set_property -dict { PACKAGE_PIN D9 IOSTANDARD LVCMOS33 } [get_ports { btn0 }]

## 4. Optional: LED0 for status indication
## LED0: H5
