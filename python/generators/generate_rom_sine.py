#!/usr/bin/env python3
"""
Generate a 12-bit signed sine-wave ROM initialization file for the CIC UART demo.

Configuration:
- Input sample rate: 1 MHz
- Sine frequency:    100 Hz
- Number of samples: 10,000 (exactly one sine period)
- Amplitude:         1,000 LSB
- Data width:        12-bit signed two's-complement
- Output format:     3 hexadecimal characters per line

Run from the project root:
    python python/generators/generate_rom_sine.py

Output:
    rtl/mem/rom_sine_100Hz.mem
"""

from pathlib import Path
import numpy as np


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FS_IN = 1_000_000       # Input sampling frequency (Hz)
F_SINE = 100            # Sine-wave frequency (Hz)
NUM_SAMPLES = 10_000    # 10,000 samples = one 100 Hz period at 1 MHz
AMPLITUDE = 1_000       # Peak amplitude in LSB
DATA_WIDTH = 12         # Signed output width


def main() -> None:
    """Generate the sine samples and write them as 12-bit hexadecimal words."""
    if FS_IN <= 0 or F_SINE <= 0 or NUM_SAMPLES <= 0:
        raise ValueError("FS_IN, F_SINE and NUM_SAMPLES must be positive.")

    signed_min = -(1 << (DATA_WIDTH - 1))
    signed_max = (1 << (DATA_WIDTH - 1)) - 1

    # Generate samples using rounding to the nearest integer.
    n = np.arange(NUM_SAMPLES, dtype=np.float64)
    samples = np.rint(
        AMPLITUDE * np.sin(2.0 * np.pi * F_SINE * n / FS_IN)
    ).astype(np.int64)

    # Ensure every value fits in the selected signed data width.
    samples = np.clip(samples, signed_min, signed_max)

    # Resolve the project root from this script's location:
    # <project_root>/python/generators/generate_rom_sine.py
    project_root = Path(__file__).resolve().parents[2]
    output_dir = project_root / "rtl" / "mem"
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / "rom_sine_100Hz.mem"
    hex_mask = (1 << DATA_WIDTH) - 1
    hex_digits = (DATA_WIDTH + 3) // 4

    with output_file.open("w", encoding="ascii", newline="\n") as file:
        for value in samples:
            # Convert signed integer to DATA_WIDTH-bit two's-complement.
            file.write(f"{int(value) & hex_mask:0{hex_digits}X}\n")

    print("ROM sine file generated successfully.")
    print(f"Output file : {output_file}")
    print(f"Samples     : {len(samples)}")
    print(f"Frequency   : {F_SINE} Hz")
    print(f"Sample rate : {FS_IN} Hz")
    print(f"Amplitude   : {AMPLITUDE} LSB")
    print(f"Value range : {int(samples.min())} to {int(samples.max())}")
    print(f"Hex width   : {hex_digits} characters per line")


if __name__ == "__main__":
    main()