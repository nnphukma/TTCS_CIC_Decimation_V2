# CIC Decimation Filter on FPGA 

Thiết kế và kiểm chứng bộ lọc giảm tần **CIC (Cascaded Integrator–Comb)** bằng Verilog HDL trên FPGA Artix-7, đi kèm mô hình tham chiếu Python Golden Model, kiểm thử Vivado XSim ba cấp độ và bản demo truyền sóng thời gian thực qua UART (`branch UART`).

---

## Demo phần cứng (Arty A7-35T + UART Visualizer) 

[![Demo phần cứng bộ lọc CIC trên Arty A7-35T + UART Visualizer](https://img.youtube.com/vi/few7uJSemjA/hqdefault.jpg)](https://www.youtube.com/watch?v=few7uJSemjA)

Xem video trên YouTube: https://www.youtube.com/watch?v=few7uJSemjA

---

## Thông số thiết kế

| Thông số | Giá trị |
| :--- | :--- |
| Cấu hình lọc | $N = 4$, $R = 16$, $M = 1$ (sau biến đổi Noble: `Integrator -> Decimator -> Comb`) |
| Độ rộng dữ liệu | Đầu vào / đầu ra `12-bit signed`, nội bộ `28-bit` (bù 2 tràn vòng, cắt MSB `[27:16]`) |
| Xung nhịp & tần số mẫu | $f_{\text{clk}} = 100\text{ MHz}$ (Clock Enable), $F_{s,\text{in}} = 1\text{ MHz} \rightarrow F_{s,\text{out}} = 62.5\text{ kHz}$ |
| Độ trễ phần cứng | `9` tầng thanh ghi (`4+1+4`), `8` chu kỳ clock (`80 ns`) từ cạnh nhận `valid_in` đến cạnh lên `valid_out` |
| Bộ nhân DSP | `0` (hoàn toàn bằng phép cộng/trừ) |

---

## Cấu trúc thư mục

```text
.
├── CIC_DecimationV2.xpr                  # Project AMD Vivado 2025.2
├── CIC_DecimationV2.srcs/
│   ├── sources_1/new/
│   │   ├── integrator.v                  # 4 tầng Integrator (28-bit pipeline)
│   │   ├── decimator.v                   # Bộ giảm tần R = 16
│   │   ├── comb.v                        # 4 tầng Comb (M = 1, 28-bit pipeline)
│   │   ├── cic_decimator.v               # Top-level lõi CIC
│   │   ├── signal_rom.v                  # ROM 10000 mẫu sin 100 Hz (demo UART)
│   │   ├── uart_tx.v                     # Bộ phát UART 8N1 (115200 baud)
│   │   ├── uart_packet_tx.v              # Đóng gói khung A5 5A | DATA | XOR
│   │   └── cic_uart_demo.v               # Top-level demo trên Arty A7-35T
│   └── sim_1/                            # Testbench (tb_integrator, tb_decimator, tb_comb, tb_cic_decimator, ...)
├── python/
│   ├── models/                           # cic_model.py, cic_fixed_point.py
│   ├── generators/                       # generate_sine_stimulus.py, generate_rom_sine.py
│   ├── analysis/                         # cic_frequency_response.py, verify_rtl_output.py
│   ├── uart_test/                        # uart_receiver.py
│   └── uart_monitor/                     # uart_monitor.py, uart_visualizer.py
├── rtl/mem/                              # Dữ liệu khởi tạo ROM (rom_sine_100Hz.mem)
├── verification/                         # Vector kiểm thử & kết quả đối chiếu
├── reports/                              # Báo cáo Vivado & hình vẽ phân tích
└── requirements.txt
```

---

## Cài đặt & chạy nhanh

### 1. Môi trường Python

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Quy trình kiểm chứng lõi CIC

```bash
python python/models/cic_model.py                       # 1. Thư viện lõi CICDecimator & tự kiểm chứng
python python/analysis/cic_frequency_response.py        # 2. Vẽ đáp ứng tần số (null tại 62.5 kHz)
python python/models/cic_fixed_point.py                 # 3. Kiểm tra bù 2 28-bit & cắt [27:16]
python python/generators/generate_sine_stimulus.py      # 4. Sinh vector .mem (Coherent Sine & Two-Tone)
# 5. Chạy Vivado XSim với tb_cic_decimator.v (Behavioral / Post-Synth / Post-Impl SDF) -> rtl_output.txt
python python/analysis/verify_rtl_output.py             # 6. Đối chiếu bit-exact & phân tích phổ FFT
```

> *Ghi chú:* `python/test.py` là tệp nháp rỗng (0 byte), không nằm trong luồng thực thi.

### 3. Demo phần cứng UART (Digilent Arty A7-35T)

```bash
python python/generators/generate_rom_sine.py           # Sinh rtl/mem/rom_sine_100Hz.mem (10000 mẫu sin 100 Hz)
# Mở Vivado, tổng hợp & nạp bitstream cho top-level cic_uart_demo.v (115200 baud, 8N1)
python python/uart_monitor/uart_visualizer.py           # Hiển thị dạng sóng & phổ FFT thời gian thực
```

Khung truyền UART (5 byte, `115200 baud, 8N1`): `[0xA5, 0x5A, sample[7:0], sample[15:8], XOR]` (mẫu 12-bit được mở rộng dấu lên 16-bit).

---

## Kết quả nổi bật

| Hạng mục | Kết quả chính |
| :--- | :--- |
| Kiểm thử đơn vị (XSim) | `32/32 PASS` (`tb_integrator`: 17/17, `tb_decimator`: 3/3, `tb_comb`: 12/12) |
| Kiểm thử tích hợp (3 cấp độ) | `312/312 PASS` (Behavioral, Post-Synthesis, Post-Implementation SDF; `0` lỗi) |
| Phân tích phổ RTL | Coherent Sine: `SNR = 67.284 dB`, `SFDR = 80.508 dBc`, `ENOB = 10.883 bit`; Two-Tone alias: `-81.94 dB` |
| Lõi `cic_decimator` (`XC7A100T`) | `228 LUT (0.36%)`, `361 FF (0.28%)`, `0 DSP`, `0 BRAM`, `WNS = +6.872 ns` ($F_{\max} \approx 319.69\text{ MHz}$), Power `0.104 W` (`Dynamic 0.007 W`, ước tính Vivado) |
| Demo `cic_uart_demo` (`XC7A35T`) | `316 LUT (1.52%)`, `465 FF (1.12%)`, `6 BRAM`, `0 DSP`, `WNS = +4.073 ns` ($F_{\max} \approx 168.72\text{ MHz}$), thực nghiệm `COM12`: `8936` gói hợp lệ (`1932.9 pkt/s`), `0` lỗi checksum/format |

---

## Tác giả

- **Sinh viên:** Nguyễn Ngọc Phú — MSSV: `DT070235`
- **Học phần:** Thực tập cơ sở 2 — Học viện Kỹ thuật Mật mã
- **GVHD:** ThS. Nguyễn Thanh Ngọc
