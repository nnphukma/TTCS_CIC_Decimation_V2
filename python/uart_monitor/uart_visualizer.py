#!/usr/bin/env python3
"""Real-time CIC UART DSP visualizer.

Receives packets using the CIC_DecimationV2 protocol:
    A5 5A DATA_LOW DATA_HIGH CHECKSUM

DATA is a signed 16-bit value sign-extended from the CIC's 12-bit output.
CHECKSUM is XOR of the first four bytes.

Features:
- Real-time CIC system telemetry: Fs_in, Fs_out CIC, UART stream rate, link load, uptime
- Real-time DSP signal measurements: fundamental frequency (Hann FFT + parabolic interpolation),
  Peak / Min-Max amplitude, RMS, DC offset
- Dual-pane visualization: time-domain waveform + live frequency-domain FFT spectrum (dBFS)
- Interactive controls: Time window selector, Show live FFT, Auto-scale Y, Pause/Resume, Clear plot

The serial reader runs in a background thread. Tkinter and Matplotlib updates
run only on the main GUI thread.
"""

from __future__ import annotations

import argparse
import math
import queue
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError as exc:  # pragma: no cover - platform dependent
    print(f"Tkinter is not available: {exc}", file=sys.stderr)
    raise SystemExit(1)

# Matplotlib is loaded only when the GUI starts, so --self-test can run
# without the plotting dependency installed.
FigureCanvasTkAgg = None
Figure = None

# Optional NumPy acceleration for real-time FFT analysis.
try:
    import numpy as np
except ImportError:  # pragma: no cover - optional for parser-only self-test
    np = None


HEADER = b"\xA5\x5A"
PACKET_LENGTH = 5
BITS_PER_UART_BYTE = 10  # 8-N-1 (1 start + 8 data + 1 stop)

# Nominal hardware parameters matching cic_uart_demo.v
DEFAULT_FS_IN = 1_000_000.0
DEFAULT_CIC_N = 4
DEFAULT_CIC_R = 16
DEFAULT_CIC_M = 1
DEFAULT_UART_SUBSAMPLE = 32
DEFAULT_SAMPLE_RATE = DEFAULT_FS_IN / DEFAULT_CIC_R / DEFAULT_UART_SUBSAMPLE  # 1953.125 Hz

DEFAULT_WINDOW_SECONDS = 0.05
DISPLAY_WINDOW_OPTIONS_MS = (20, 50, 100, 250, 500, 1000)
MAX_DISPLAY_HISTORY_SECONDS = 1.5

FFT_ANALYSIS_SAMPLES = 1024
MIN_FFT_SAMPLES = 128
FFT_UPDATE_INTERVAL_S = 0.20
FULL_SCALE_12BIT = 2048.0


@dataclass(frozen=True)
class ReceivedPacket:
    sample: int
    raw: bytes


@dataclass(frozen=True)
class SignalMetrics:
    count: int
    min_val: float
    max_val: float
    peak_amp: float
    dc_offset: float
    rms: float
    freq_hz: Optional[float] = None
    peak_dbfs: Optional[float] = None
    freqs_hz: Optional[object] = None
    spec_dbfs: Optional[object] = None
    fft_len: int = 0


def analyze_signal(
    samples: list[int] | deque[int],
    sample_rate: float,
    compute_spectrum: bool = True,
) -> Optional[SignalMetrics]:
    """Compute real-time time-domain metrics and Hann-windowed FFT spectrum."""
    if not samples:
        return None

    # Use up to FFT_ANALYSIS_SAMPLES most recent samples for consistent stats & FFT.
    if len(samples) > FFT_ANALYSIS_SAMPLES:
        window = list(samples)[-FFT_ANALYSIS_SAMPLES:]
    else:
        window = list(samples)

    n_all = len(window)

    if np is None:
        min_v = float(min(window))
        max_v = float(max(window))
        dc = sum(window) / n_all
        var = sum((v - dc) ** 2 for v in window) / n_all
        return SignalMetrics(
            count=n_all,
            min_val=min_v,
            max_val=max_v,
            peak_amp=(max_v - min_v) / 2.0,
            dc_offset=dc,
            rms=math.sqrt(var),
        )

    arr = np.asarray(window, dtype=np.float64)
    min_v = float(np.min(arr))
    max_v = float(np.max(arr))
    peak_amp = (max_v - min_v) / 2.0
    dc = float(np.mean(arr))
    ac = arr - dc
    rms = float(np.sqrt(np.mean(ac * ac)))

    freq_hz: Optional[float] = None
    peak_dbfs: Optional[float] = None
    freqs_hz = None
    spec_dbfs = None
    fft_len = 0

    if compute_spectrum and n_all >= MIN_FFT_SAMPLES and sample_rate > 0:
        fft_len = n_all
        w = np.hanning(fft_len)
        w_sum = float(np.sum(w))
        # Hann-weighted mean suppresses partial-cycle leakage in DC offset estimate.
        dc = float(np.sum(arr * w) / max(w_sum, 1e-12))
        ac = arr - dc
        rms = float(np.sqrt(np.sum((ac * ac) * w) / max(w_sum, 1e-12)))
        spec = np.fft.rfft(ac * w)
        mag = np.abs(spec)
        amp_lsb = mag / max(w_sum / 2.0, 1e-12)
        dbfs = 20.0 * np.log10(np.maximum(amp_lsb / FULL_SCALE_12BIT, 1e-6))
        freqs = np.fft.rfftfreq(fft_len, d=1.0 / sample_rate)

        freqs_hz = freqs
        spec_dbfs = dbfs

        if peak_amp >= 5.0 and len(mag) > 3:
            k = 1 + int(np.argmax(mag[1:]))
            delta = 0.0
            if 1 <= k < len(dbfs) - 1:
                y_l = float(dbfs[k - 1])
                y_c = float(dbfs[k])
                y_r = float(dbfs[k + 1])
                denom = y_l - 2.0 * y_c + y_r
                if abs(denom) > 1e-12:
                    delta = max(-0.5, min(0.5, 0.5 * (y_l - y_r) / denom))
            freq_hz = (k + delta) * (sample_rate / fft_len)
            peak_dbfs = float(dbfs[k])

    return SignalMetrics(
        count=n_all,
        min_val=min_v,
        max_val=max_v,
        peak_amp=peak_amp,
        dc_offset=dc,
        rms=rms,
        freq_hz=freq_hz,
        peak_dbfs=peak_dbfs,
        freqs_hz=freqs_hz,
        spec_dbfs=spec_dbfs,
        fft_len=fft_len,
    )


def format_freq(freq_hz: float) -> str:
    """Format frequency neatly with Hz / kHz / MHz units."""
    if freq_hz >= 1_000_000.0:
        return f"{freq_hz / 1_000_000.0:.3f} MHz"
    if freq_hz >= 1_000.0:
        return f"{freq_hz / 1_000.0:.2f} kHz"
    return f"{freq_hz:.2f} Hz"


def format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class PacketParser:
    """Incremental parser with header resynchronization and validation."""

    def __init__(self) -> None:
        self.buffer = bytearray()
        self.valid_packets = 0
        self.checksum_errors = 0
        self.format_errors = 0
        self.discarded_bytes = 0

    def feed(self, data: bytes) -> list[ReceivedPacket]:
        self.buffer.extend(data)
        packets: list[ReceivedPacket] = []

        while True:
            header_pos = self.buffer.find(HEADER)

            if header_pos < 0:
                # Keep a possible first header byte across serial reads.
                keep = self.buffer[-1:] if self.buffer.endswith(HEADER[:1]) else b""
                self.discarded_bytes += len(self.buffer) - len(keep)
                self.buffer[:] = keep
                break

            if header_pos > 0:
                self.discarded_bytes += header_pos
                del self.buffer[:header_pos]

            if len(self.buffer) < PACKET_LENGTH:
                break

            frame = bytes(self.buffer[:PACKET_LENGTH])
            expected_checksum = frame[0] ^ frame[1] ^ frame[2] ^ frame[3]

            if frame[4] != expected_checksum:
                self.checksum_errors += 1
                self.discarded_bytes += 1
                del self.buffer[0]
                continue

            # sample_data is 12-bit signed. In the 16-bit packet,
            # bits [15:12] must repeat bit 11 (frame[3], bit 3).
            sign_bit = (frame[3] >> 3) & 0x01
            expected_upper_nibble = 0xF0 if sign_bit else 0x00

            if (frame[3] & 0xF0) != expected_upper_nibble:
                self.format_errors += 1
                self.discarded_bytes += 1
                del self.buffer[0]
                continue

            sample = int.from_bytes(frame[2:4], byteorder="little", signed=True)
            packets.append(ReceivedPacket(sample=sample, raw=frame))
            self.valid_packets += 1
            del self.buffer[:PACKET_LENGTH]

        return packets


# -----------------------------------------------------------------------------
# GUI
# -----------------------------------------------------------------------------
class CICUARTVisualizer:
    def __init__(
        self,
        root: tk.Tk,
        initial_port: Optional[str],
        baud_rate: int,
        sample_rate: float,
        window_seconds: float,
        fs_in: float = DEFAULT_FS_IN,
        decimation: int = DEFAULT_CIC_R,
        uart_div: int = DEFAULT_UART_SUBSAMPLE,
    ) -> None:
        self.root = root
        self.sample_rate = sample_rate
        self.nominal_fs_in = fs_in
        self.decimation = decimation
        self.uart_div = uart_div
        self.nominal_fs_out = fs_in / max(decimation, 1)
        self.window_seconds = window_seconds
        self.current_baud = baud_rate

        self.serial_obj = None
        self.reader_thread: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self.stats_lock = threading.Lock()
        self.reader_stats = {
            "valid_packets": 0,
            "checksum_errors": 0,
            "format_errors": 0,
            "discarded_bytes": 0,
            "queue_drops": 0,
            "error": None,
            "finished": False,
        }

        # The queue separates serial reception from GUI rendering.
        self.packet_queue: queue.Queue[ReceivedPacket] = queue.Queue(maxsize=50000)
        # Keep enough history for both the largest time window and the FFT window.
        max_history = max(
            FFT_ANALYSIS_SAMPLES,
            int(self.sample_rate * MAX_DISPLAY_HISTORY_SECONDS),
        )
        self.sample_history: deque[int] = deque(maxlen=max_history)

        self.connected = False
        self.connect_time: Optional[float] = None
        self.paused = False
        self.last_sample: Optional[int] = None
        self.last_raw_packet = "—"
        self.rate_last_time = time.monotonic()
        self.rate_last_count = 0
        self.current_rate = 0.0
        self.last_fft_update = 0.0
        self.last_metrics: Optional[SignalMetrics] = None

        self.root.title("CIC UART Monitor — Real-time DSP Visualizer")
        self.root.geometry("1220x860")
        self.root.minsize(980, 700)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_interface(initial_port, baud_rate)
        self.refresh_ports()

        self.root.after(50, self.update_gui)

        if initial_port:
            self.root.after(350, self.connect_serial)

    # ------------------------------------------------------------------
    # Interface construction
    # ------------------------------------------------------------------
    def _build_interface(self, initial_port: Optional[str], baud_rate: int) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("Title.TLabel", font=("Segoe UI", 16, "bold"))
        style.configure("MetricValue.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("MetricValueSmall.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("MetricName.TLabel", font=("Segoe UI", 8))
        style.configure("MetricSub.TLabel", font=("Segoe UI", 8), foreground="#64748B")
        style.configure("Status.TLabel", font=("Segoe UI", 10, "bold"))
        style.configure("LinkMeta.TLabel", font=("Consolas", 9), foreground="#334155")

        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Header bar
        header = ttk.Frame(outer)
        header.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            header,
            text="CIC UART Monitor — Real-time DSP Visualizer",
            style="Title.TLabel",
        ).pack(side=tk.LEFT)
        ttk.Label(
            header,
            text=(
                f"CIC: N={DEFAULT_CIC_N}, R={self.decimation}, M={DEFAULT_CIC_M} (12→28→12b)"
                f"  |  A5 5A DATA XOR  |  8-N-1"
            ),
            font=("Consolas", 9),
            foreground="#475569",
        ).pack(side=tk.RIGHT, padx=4)

        # Connection controls + Uptime & UART load
        connection = ttk.LabelFrame(outer, text="Serial connection", padding=8)
        connection.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(connection, text="COM port").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.port_var = tk.StringVar(value=initial_port or "")
        self.port_combo = ttk.Combobox(
            connection,
            textvariable=self.port_var,
            width=14,
            state="readonly",
        )
        self.port_combo.grid(row=0, column=1, padx=(0, 8), sticky="w")

        self.refresh_button = ttk.Button(
            connection, text="Refresh", command=self.refresh_ports
        )
        self.refresh_button.grid(row=0, column=2, padx=(0, 14))

        ttk.Label(connection, text="Baud rate").grid(row=0, column=3, sticky="w", padx=(0, 6))
        self.baud_var = tk.StringVar(value=str(baud_rate))
        self.baud_combo = ttk.Combobox(
            connection,
            textvariable=self.baud_var,
            values=("9600", "19200", "38400", "57600", "115200", "230400", "460800"),
            width=10,
        )
        self.baud_combo.grid(row=0, column=4, padx=(0, 10), sticky="w")

        self.connect_button = ttk.Button(
            connection, text="Connect", command=self.connect_serial
        )
        self.connect_button.grid(row=0, column=5, padx=(0, 12))

        self.status_var = tk.StringVar(value="Disconnected")
        self.status_label = ttk.Label(
            connection,
            textvariable=self.status_var,
            style="Status.TLabel",
            foreground="#B45309",
        )
        self.status_label.grid(row=0, column=6, sticky="w")

        self.uptime_var = tk.StringVar(value="Uptime: 00:00:00")
        self.uart_load_var = tk.StringVar(value="UART Load: 0.0%")
        ttk.Label(connection, textvariable=self.uart_load_var, style="LinkMeta.TLabel").grid(
            row=0, column=7, padx=(12, 12), sticky="e"
        )
        ttk.Label(connection, textvariable=self.uptime_var, style="LinkMeta.TLabel").grid(
            row=0, column=8, sticky="e"
        )
        connection.columnconfigure(6, weight=1)

        # Panel 1: CIC System & Real-time Signal Parameters
        dsp_frame = ttk.LabelFrame(
            outer,
            text="CIC System & Real-time Signal Parameters",
            padding=6,
        )
        dsp_frame.pack(fill=tk.X, pady=(0, 8))

        self.dsp_vars: dict[str, tk.StringVar] = {}
        self.dsp_sub_vars: dict[str, tk.StringVar] = {}
        dsp_specs = [
            ("fs_in", "Fs_in (Input rate)", f"{format_freq(self.nominal_fs_in)} (nom)", f"nom: {format_freq(self.nominal_fs_in)}", "#0F172A"),
            ("fs_out", f"Fs_out CIC (÷{self.decimation})", f"{format_freq(self.nominal_fs_out)} (nom)", f"nom: {format_freq(self.nominal_fs_out)}", "#0F172A"),
            ("uart_rate", f"UART Stream (÷{self.uart_div})", "0.0 pkt/s", f"nom: {self.sample_rate:,.1f} Hz", "#0F172A"),
            ("sig_freq", "Signal Freq (FFT)", "—", "wait ≥128 samples", "#1D4ED8"),
            ("peak", "Peak / Min–Max", "—", "range: —", "#087F5B"),
            ("rms", "RMS / DC Offset", "—", "DC: —", "#087F5B"),
        ]

        for col, (key, label, init_val, init_sub, color) in enumerate(dsp_specs):
            cell = ttk.Frame(dsp_frame, padding=(8, 2))
            cell.grid(row=0, column=col, sticky="nsew")
            ttk.Label(cell, text=label, style="MetricName.TLabel").pack(anchor="w")
            val_var = tk.StringVar(value=init_val)
            sub_var = tk.StringVar(value=init_sub)
            self.dsp_vars[key] = val_var
            self.dsp_sub_vars[key] = sub_var
            ttk.Label(
                cell,
                textvariable=val_var,
                style="MetricValue.TLabel",
                foreground=color,
            ).pack(anchor="w")
            ttk.Label(cell, textvariable=sub_var, style="MetricSub.TLabel").pack(anchor="w")
            dsp_frame.columnconfigure(col, weight=1)

        # Panel 2: Link Integrity & Packet Statistics
        metrics = ttk.LabelFrame(outer, text="Link Integrity & Packet Statistics", padding=6)
        metrics.pack(fill=tk.X, pady=(0, 8))

        self.metric_vars: dict[str, tk.StringVar] = {}
        metric_specs = [
            ("packets", "Valid packets", "0"),
            ("sample", "Latest sample", "—"),
            ("checksum", "Checksum errors", "0"),
            ("format", "Format errors", "0"),
            ("discarded", "Discarded bytes", "0"),
            ("queue_drops", "GUI queue drops", "0"),
            ("raw_hex", "Last frame (hex)", "—"),
        ]

        for column, (key, label, initial) in enumerate(metric_specs):
            cell = ttk.Frame(metrics, padding=(8, 1))
            cell.grid(row=0, column=column, sticky="nsew")
            ttk.Label(cell, text=label, style="MetricName.TLabel").pack(anchor="w")
            variable = tk.StringVar(value=initial)
            self.metric_vars[key] = variable
            style_name = "MetricValueSmall.TLabel"
            font_override = ("Consolas", 11, "bold") if key == "raw_hex" else None
            lbl = ttk.Label(cell, textvariable=variable, style=style_name)
            if font_override:
                lbl.configure(font=font_override)
            lbl.pack(anchor="w")
            metrics.columnconfigure(column, weight=2 if key == "raw_hex" else 1)

        # Plots Area
        plot_frame = ttk.LabelFrame(outer, text="Real-time Signal Analysis", padding=6)
        plot_frame.pack(fill=tk.BOTH, expand=True)

        self.show_fft_var = tk.BooleanVar(value=True)
        self.autoscale_var = tk.BooleanVar(value=False)

        self.figure = Figure(figsize=(11, 5.4), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.figure, master=plot_frame)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.pack(fill=tk.BOTH, expand=True)

        self.axes = None
        self.fft_axes = None
        self.signal_line = None
        self.fft_line = None
        self.fft_peak_marker = None
        self.fft_peak_text = None
        self._configure_axes()
        self.canvas.draw()

        # Controls bar
        plot_controls = ttk.Frame(plot_frame)
        plot_controls.pack(fill=tk.X, pady=(6, 0))

        ttk.Label(plot_controls, text="Time window:").pack(side=tk.LEFT, padx=(2, 5))
        initial_window = self._window_label(self.window_seconds)
        window_values = [f"{value} ms" for value in DISPLAY_WINDOW_OPTIONS_MS]
        if initial_window not in window_values:
            window_values.append(initial_window)
        self.window_var = tk.StringVar(value=initial_window)
        self.window_combo = ttk.Combobox(
            plot_controls,
            textvariable=self.window_var,
            values=window_values,
            width=9,
            state="readonly",
        )
        self.window_combo.pack(side=tk.LEFT, padx=(0, 12))
        self.window_combo.bind("<<ComboboxSelected>>", self.on_window_change)

        ttk.Checkbutton(
            plot_controls,
            text="Show live FFT",
            variable=self.show_fft_var,
            command=self.toggle_fft,
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Checkbutton(
            plot_controls,
            text="Auto-scale Y",
            variable=self.autoscale_var,
            command=self.toggle_autoscale,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.plot_info_var = tk.StringVar()
        ttk.Label(
            plot_controls,
            textvariable=self.plot_info_var,
            foreground="#475569",
        ).pack(side=tk.LEFT)
        self._update_plot_info()

        ttk.Button(
            plot_controls,
            text="Clear plot",
            command=self.clear_plot,
        ).pack(side=tk.RIGHT, padx=(6, 0))

        self.pause_button = ttk.Button(
            plot_controls,
            text="Pause",
            command=self.toggle_pause,
        )
        self.pause_button.pack(side=tk.RIGHT)

    def _configure_axes(self) -> None:
        self.figure.clear()
        if self.show_fft_var.get():
            gs = self.figure.add_gridspec(2, 1, height_ratios=[1.25, 1.0], hspace=0.42)
            self.axes = self.figure.add_subplot(gs[0])
            self.fft_axes = self.figure.add_subplot(gs[1])
            self.figure.subplots_adjust(left=0.075, right=0.98, top=0.93, bottom=0.095)
        else:
            self.axes = self.figure.add_subplot(111)
            self.fft_axes = None
            self.figure.subplots_adjust(left=0.075, right=0.98, top=0.92, bottom=0.11)

        # Time-domain subplot
        self.axes.set_title(
            "Time-Domain Waveform (CIC Output)",
            pad=6,
            fontsize=10.5,
            fontweight="bold",
        )
        self.axes.set_xlabel("Time before latest sample (ms)", fontsize=9)
        self.axes.set_ylabel("Amplitude (12-bit LSB)", fontsize=9)
        self.axes.set_xlim(-self.window_seconds * 1000.0, 0)
        self.axes.set_ylim(-1150, 1150)
        self.axes.set_yticks(range(-1000, 1001, 250))
        self.axes.grid(True, which="major", alpha=0.25, linewidth=0.7)
        self.axes.axhline(0, color="#64748B", linewidth=0.9, alpha=0.65)
        (self.signal_line,) = self.axes.plot(
            [],
            [],
            color="#087F5B",
            linewidth=1.1,
            marker="o",
            markersize=2.3,
            markeredgewidth=0,
            antialiased=True,
        )

        # Frequency-domain FFT subplot
        if self.fft_axes is not None:
            nyquist = self.sample_rate / 2.0
            self.fft_axes.set_title(
                f"Live FFT Spectrum (Hann Window, up to {FFT_ANALYSIS_SAMPLES} pts)",
                pad=6,
                fontsize=10.5,
                fontweight="bold",
            )
            self.fft_axes.set_xlabel(
                f"Frequency (Hz)  [Nyquist = {nyquist:.1f} Hz]",
                fontsize=9,
            )
            self.fft_axes.set_ylabel("Magnitude (dBFS)", fontsize=9)
            self.fft_axes.set_xlim(0, nyquist)
            self.fft_axes.set_ylim(-100, 5)
            self.fft_axes.grid(True, which="major", alpha=0.25, linewidth=0.7)
            (self.fft_line,) = self.fft_axes.plot(
                [],
                [],
                color="#1D4ED8",
                linewidth=1.1,
                antialiased=True,
            )
            (self.fft_peak_marker,) = self.fft_axes.plot(
                [],
                [],
                marker="o",
                color="#DC2626",
                markersize=6,
                linestyle="None",
                zorder=6,
            )
            self.fft_peak_text = self.fft_axes.text(
                0.985,
                0.90,
                "Peak: —",
                transform=self.fft_axes.transAxes,
                ha="right",
                va="top",
                fontsize=8.8,
                fontfamily="monospace",
                bbox=dict(
                    boxstyle="round,pad=0.35",
                    facecolor="#F8FAFC",
                    edgecolor="#94A3B8",
                    alpha=0.95,
                ),
            )
        else:
            self.fft_line = None
            self.fft_peak_marker = None
            self.fft_peak_text = None

    # ------------------------------------------------------------------
    # Serial ports
    # ------------------------------------------------------------------
    def refresh_ports(self) -> None:
        try:
            from serial.tools import list_ports
        except ImportError:
            messagebox.showerror(
                "Missing dependency",
                "pyserial is not installed.\n\nRun: python -m pip install pyserial",
            )
            return

        ports = sorted(port.device for port in list_ports.comports())
        current = self.port_var.get().strip()

        if current and current not in ports:
            ports.append(current)

        self.port_combo["values"] = ports

        if ports:
            if current in ports:
                self.port_var.set(current)
            else:
                self.port_var.set(ports[0])
        else:
            self.port_var.set("")
            self.status_var.set("No serial ports found")
            self.status_label.configure(foreground="#B45309")

    def connect_serial(self) -> None:
        if self.connected:
            self.disconnect_serial()
            return

        port = self.port_var.get().strip()
        if not port:
            messagebox.showwarning("Select COM port", "Please select a serial port first.")
            return

        try:
            baud = int(self.baud_var.get().strip())
            if baud <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid baud rate", "Baud rate must be a positive integer.")
            return

        try:
            import serial
        except ImportError:
            messagebox.showerror(
                "Missing dependency",
                "pyserial is not installed.\n\nRun: python -m pip install pyserial",
            )
            return

        try:
            ser = serial.Serial(
                port=port,
                baudrate=baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.1,
            )
            ser.reset_input_buffer()
        except (serial.SerialException, OSError) as exc:
            messagebox.showerror("Serial connection failed", str(exc))
            self.status_var.set("Connection failed")
            self.status_label.configure(foreground="#B91C1C")
            return

        self.serial_obj = ser
        self.current_baud = baud
        self.stop_event.clear()

        with self.stats_lock:
            self.reader_stats.update(
                valid_packets=0,
                checksum_errors=0,
                format_errors=0,
                discarded_bytes=0,
                queue_drops=0,
                error=None,
                finished=False,
            )

        self._clear_pending_queue()
        self.sample_history.clear()
        self.last_sample = None
        self.last_raw_packet = "—"
        self.last_metrics = None
        self.current_rate = 0.0
        self.rate_last_time = time.monotonic()
        self.rate_last_count = 0
        self.last_fft_update = 0.0
        self.connect_time = time.monotonic()
        self.paused = False
        self.pause_button.configure(text="Pause")
        self._refresh_metrics()
        self._redraw_waveform()
        self._redraw_fft()

        self.connected = True
        self.connect_button.configure(text="Disconnect")
        self.port_combo.configure(state="disabled")
        self.baud_combo.configure(state="disabled")
        self.refresh_button.configure(state="disabled")
        self.status_var.set(f"Connected: {port} @ {baud}")
        self.status_label.configure(foreground="#15803D")

        self.reader_thread = threading.Thread(
            target=self._serial_reader,
            args=(ser,),
            name="CIC-UART-Reader",
            daemon=True,
        )
        self.reader_thread.start()

    def disconnect_serial(self, update_status: bool = True) -> None:
        self.stop_event.set()

        ser = self.serial_obj
        self.serial_obj = None

        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

        thread = self.reader_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.4)
        self.reader_thread = None

        self.connected = False
        self.connect_time = None
        self.current_rate = 0.0
        self.connect_button.configure(text="Connect")
        self.port_combo.configure(state="readonly")
        self.baud_combo.configure(state="normal")
        self.refresh_button.configure(state="normal")

        if update_status:
            self.status_var.set("Disconnected")
            self.status_label.configure(foreground="#B45309")

    def _serial_reader(self, ser) -> None:
        parser = PacketParser()

        try:
            while not self.stop_event.is_set():
                data = ser.read(ser.in_waiting or 1)

                if data:
                    packets = parser.feed(data)

                    for packet in packets:
                        try:
                            self.packet_queue.put_nowait(packet)
                        except queue.Full:
                            with self.stats_lock:
                                self.reader_stats["queue_drops"] += 1

                with self.stats_lock:
                    self.reader_stats["valid_packets"] = parser.valid_packets
                    self.reader_stats["checksum_errors"] = parser.checksum_errors
                    self.reader_stats["format_errors"] = parser.format_errors
                    self.reader_stats["discarded_bytes"] = parser.discarded_bytes

        except Exception as exc:
            if not self.stop_event.is_set():
                with self.stats_lock:
                    self.reader_stats["error"] = str(exc)

        finally:
            with self.stats_lock:
                self.reader_stats["finished"] = True
                self.reader_stats["valid_packets"] = parser.valid_packets
                self.reader_stats["checksum_errors"] = parser.checksum_errors
                self.reader_stats["format_errors"] = parser.format_errors
                self.reader_stats["discarded_bytes"] = parser.discarded_bytes

    # ------------------------------------------------------------------
    # GUI updates
    # ------------------------------------------------------------------
    def update_gui(self) -> None:
        if not self.root.winfo_exists():
            return

        new_data = False
        drained = 0

        # Always drain the queue to avoid buffer buildup even while paused.
        while drained < 20000:
            try:
                packet = self.packet_queue.get_nowait()
            except queue.Empty:
                break

            if not self.paused:
                self.sample_history.append(packet.sample)
                self.last_sample = packet.sample
                self.last_raw_packet = " ".join(f"{byte:02X}" for byte in packet.raw)
                new_data = True
            drained += 1

        now = time.monotonic()
        with self.stats_lock:
            stats = dict(self.reader_stats)

        interval = now - self.rate_last_time
        if interval >= 0.5:
            packet_delta = stats["valid_packets"] - self.rate_last_count
            self.current_rate = max(0.0, packet_delta / interval)
            self.rate_last_count = stats["valid_packets"]
            self.rate_last_time = now

        if not self.paused:
            fft_due = (now - self.last_fft_update) >= FFT_UPDATE_INTERVAL_S
            if self.sample_history and (new_data or self.last_metrics is None) and fft_due:
                self.last_metrics = analyze_signal(
                    self.sample_history,
                    self.sample_rate,
                    compute_spectrum=True,
                )
                self.last_fft_update = now
                self._redraw_fft()
                self._update_plot_info()

            self._refresh_metrics(stats)

            if new_data:
                self._redraw_waveform()
        else:
            # Keep link health / uptime fresh even when display is paused.
            self._refresh_link_meta()

        if stats["error"] and self.connected:
            error_text = stats["error"]
            self.disconnect_serial(update_status=False)
            self.status_var.set(f"Serial error: {error_text}")
            self.status_label.configure(foreground="#B91C1C")

        self.root.after(50, self.update_gui)

    def _refresh_link_meta(self) -> None:
        if self.connect_time is not None:
            self.uptime_var.set(f"Uptime: {format_uptime(time.monotonic() - self.connect_time)}")
        else:
            self.uptime_var.set("Uptime: 00:00:00")

        max_pkt_rate = self.current_baud / (PACKET_LENGTH * BITS_PER_UART_BYTE)
        load_pct = (self.current_rate / max_pkt_rate * 100.0) if max_pkt_rate > 0 else 0.0
        self.uart_load_var.set(f"UART Load: {load_pct:.1f}%")

    def _refresh_metrics(self, stats: Optional[dict] = None) -> None:
        if stats is None:
            with self.stats_lock:
                stats = dict(self.reader_stats)

        self._refresh_link_meta()

        # System frequencies (live derived from packet rate when active, else nominal)
        if self.current_rate > 10.0:
            eff_fs_out = self.current_rate * self.uart_div
            eff_fs_in = eff_fs_out * self.decimation
            self.dsp_vars["fs_in"].set(format_freq(eff_fs_in))
            self.dsp_vars["fs_out"].set(format_freq(eff_fs_out))
        else:
            self.dsp_vars["fs_in"].set(f"{format_freq(self.nominal_fs_in)} (nom)")
            self.dsp_vars["fs_out"].set(f"{format_freq(self.nominal_fs_out)} (nom)")
        self.dsp_vars["uart_rate"].set(f"{self.current_rate:,.1f} pkt/s")

        # Real-time DSP signal parameters
        m = self.last_metrics
        if m is not None:
            if m.freq_hz is not None:
                self.dsp_vars["sig_freq"].set(format_freq(m.freq_hz))
                if m.peak_dbfs is not None:
                    self.dsp_sub_vars["sig_freq"].set(f"{m.peak_dbfs:.1f} dBFS | {m.fft_len} pts")
                else:
                    self.dsp_sub_vars["sig_freq"].set(f"{m.fft_len} pts")
            else:
                self.dsp_vars["sig_freq"].set("—")
                if m.count < MIN_FFT_SAMPLES:
                    self.dsp_sub_vars["sig_freq"].set(f"wait ({m.count}/{MIN_FFT_SAMPLES})")
                else:
                    self.dsp_sub_vars["sig_freq"].set("low amplitude / DC")

            self.dsp_vars["peak"].set(f"±{m.peak_amp:.0f} LSB")
            self.dsp_sub_vars["peak"].set(f"{m.min_val:.0f} .. {m.max_val:.0f} LSB")
            self.dsp_vars["rms"].set(f"{m.rms:.1f} LSB")
            self.dsp_sub_vars["rms"].set(f"DC: {m.dc_offset:+.1f} LSB")
        else:
            self.dsp_vars["sig_freq"].set("—")
            self.dsp_sub_vars["sig_freq"].set(f"wait ≥{MIN_FFT_SAMPLES} samples")
            self.dsp_vars["peak"].set("—")
            self.dsp_sub_vars["peak"].set("range: —")
            self.dsp_vars["rms"].set("—")
            self.dsp_sub_vars["rms"].set("DC: —")

        # Link counters
        self.metric_vars["packets"].set(f"{stats['valid_packets']:,}")
        self.metric_vars["sample"].set(
            f"{self.last_sample:d}" if self.last_sample is not None else "—"
        )
        self.metric_vars["checksum"].set(f"{stats['checksum_errors']:,}")
        self.metric_vars["format"].set(f"{stats['format_errors']:,}")
        self.metric_vars["discarded"].set(f"{stats['discarded_bytes']:,}")
        self.metric_vars["queue_drops"].set(f"{stats['queue_drops']:,}")
        self.metric_vars["raw_hex"].set(self.last_raw_packet)

    def _redraw_waveform(self) -> None:
        values = list(self.sample_history)
        if not values:
            self.signal_line.set_data([], [])
            if not self.autoscale_var.get():
                self.axes.set_ylim(-1150, 1150)
                self.axes.set_yticks(range(-1000, 1001, 250))
            self.canvas.draw_idle()
            return

        count = len(values)
        x_values_ms = [
            ((index - count + 1) / self.sample_rate) * 1000.0
            for index in range(count)
        ]
        self.signal_line.set_data(x_values_ms, values)
        self.axes.set_xlim(-self.window_seconds * 1000.0, 0)

        if self.autoscale_var.get():
            vis_count = max(2, int(self.window_seconds * self.sample_rate) + 2)
            vis_vals = values[-vis_count:]
            lo = min(vis_vals)
            hi = max(vis_vals)
            span = max(hi - lo, 20.0)
            pad = span * 0.15
            self.axes.set_ylim(lo - pad, hi + pad)
            self.axes.yaxis.set_major_locator(
                __import__("matplotlib.ticker", fromlist=["MaxNLocator"]).MaxNLocator(nbins=6)
            )
        else:
            self.axes.set_ylim(-1150, 1150)
            self.axes.set_yticks(range(-1000, 1001, 250))

        self.canvas.draw_idle()

    def _redraw_fft(self) -> None:
        if self.fft_axes is None or self.fft_line is None:
            return

        m = self.last_metrics
        if m is None or m.freqs_hz is None or m.spec_dbfs is None:
            self.fft_line.set_data([], [])
            self.fft_peak_marker.set_data([], [])
            self.fft_peak_text.set_text("Peak: —")
            self.canvas.draw_idle()
            return

        self.fft_line.set_data(m.freqs_hz, m.spec_dbfs)
        if m.freq_hz is not None and m.peak_dbfs is not None:
            self.fft_peak_marker.set_data([m.freq_hz], [m.peak_dbfs])
            self.fft_peak_text.set_text(
                f"Peak: {format_freq(m.freq_hz)} | {m.peak_dbfs:.1f} dBFS"
            )
        else:
            self.fft_peak_marker.set_data([], [])
            self.fft_peak_text.set_text("Peak: — (low signal)")

        self.fft_axes.set_title(
            f"Live FFT Spectrum (Hann Window, {m.fft_len} pts)",
            pad=6,
            fontsize=10.5,
            fontweight="bold",
        )
        self.canvas.draw_idle()

    @staticmethod
    def _window_label(seconds: float) -> str:
        milliseconds = seconds * 1000.0
        if abs(milliseconds - round(milliseconds)) < 1e-6:
            return f"{int(round(milliseconds))} ms"
        return f"{milliseconds:g} ms"

    def _update_plot_info(self) -> None:
        ref_freq = (
            self.last_metrics.freq_hz
            if (self.last_metrics is not None and self.last_metrics.freq_hz is not None)
            else 100.0
        )
        cycles = self.window_seconds * ref_freq
        fft_pts = (
            self.last_metrics.fft_len
            if (self.last_metrics is not None and self.last_metrics.fft_len > 0)
            else 0
        )
        fft_text = f"FFT: {fft_pts} pts" if fft_pts else f"FFT: wait ≥{MIN_FFT_SAMPLES}"
        self.plot_info_var.set(
            f"{self.sample_rate:.1f} samples/s  |  "
            f"{self.window_seconds * 1000.0:g} ms (~{cycles:.1f} cycles @ {ref_freq:.1f} Hz)  |  "
            f"{fft_text}"
        )

    def on_window_change(self, _event=None) -> None:
        try:
            label = self.window_var.get().strip().lower()
            if not label.endswith("ms"):
                raise ValueError("Select a time window in milliseconds.")
            milliseconds = float(label[:-2].strip())
            if milliseconds <= 0 or milliseconds > MAX_DISPLAY_HISTORY_SECONDS * 1000:
                raise ValueError("Time window is outside the supported range.")
        except ValueError as exc:
            messagebox.showerror("Invalid time window", str(exc))
            self.window_var.set(self._window_label(self.window_seconds))
            return

        self.window_seconds = milliseconds / 1000.0
        self._update_plot_info()
        self._redraw_waveform()

    def toggle_fft(self) -> None:
        self._configure_axes()
        self._redraw_waveform()
        self._redraw_fft()
        self.canvas.draw_idle()

    def toggle_autoscale(self) -> None:
        self._redraw_waveform()

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.pause_button.configure(text="Resume" if self.paused else "Pause")

    def clear_plot(self) -> None:
        self.sample_history.clear()
        self.last_metrics = None
        self.last_fft_update = 0.0
        self._refresh_metrics()
        self._update_plot_info()
        self._redraw_waveform()
        self._redraw_fft()

    def _clear_pending_queue(self) -> None:
        while True:
            try:
                self.packet_queue.get_nowait()
            except queue.Empty:
                break

    def on_close(self) -> None:
        self.disconnect_serial(update_status=False)
        self.root.destroy()


# -----------------------------------------------------------------------------
# Self-test (does not require a serial port or GUI window)
# -----------------------------------------------------------------------------
def make_test_packet(sample: int) -> bytes:
    if not -2048 <= sample <= 2047:
        raise ValueError("Sample must fit in signed 12-bit range")

    raw = sample & 0xFFFF
    packet = bytearray((0xA5, 0x5A, raw & 0xFF, (raw >> 8) & 0xFF))
    packet.append(packet[0] ^ packet[1] ^ packet[2] ^ packet[3])
    return bytes(packet)


def run_self_test() -> int:
    # 1. Packet parser test
    expected = [0, 297, 584, 2047, -1, -123, -2048]
    valid_frames = b"".join(make_test_packet(value) for value in expected)
    bad = bytearray(make_test_packet(1234))
    bad[4] ^= 0x01

    parser = PacketParser()
    decoded: list[ReceivedPacket] = []
    stream = b"\x00\x33" + valid_frames[:15] + bytes(bad) + valid_frames[15:]

    for chunk in (stream[:1], stream[1:8], stream[8:19], stream[19:]):
        decoded.extend(parser.feed(chunk))

    actual = [packet.sample for packet in decoded]
    checks = (
        actual == expected,
        parser.valid_packets == 7,
        parser.checksum_errors == 1,
        parser.format_errors == 0,
    )

    if not all(checks):
        print("[FAIL] UART visualizer parser self-test")
        print(f"Expected samples: {expected}")
        print(f"Actual samples  : {actual}")
        print(f"Valid packets   : {parser.valid_packets}")
        print(f"Checksum errors : {parser.checksum_errors}")
        print(f"Format errors   : {parser.format_errors}")
        return 1

    print("[PASS] UART visualizer parser self-test")
    print(f"Valid packets   : {parser.valid_packets}")
    print(f"Checksum errors : {parser.checksum_errors}")
    print(f"Decoded samples : {actual}")
    print("Sign extension  : valid")

    # 2. Real-time DSP signal analyzer test (100 Hz sine @ 1953.125 Hz)
    fs = DEFAULT_SAMPLE_RATE
    f_test = 100.0
    amp = 1000.0
    synth = [
        int(round(amp * math.sin(2.0 * math.pi * f_test * n / fs)))
        for n in range(FFT_ANALYSIS_SAMPLES)
    ]
    metrics = analyze_signal(synth, fs, compute_spectrum=True)
    if metrics is None:
        print("[FAIL] Signal analyzer returned None")
        return 1

    assert 995.0 <= metrics.peak_amp <= 1005.0, f"Peak mismatch: {metrics.peak_amp}"
    assert 695.0 <= metrics.rms <= 720.0, f"RMS mismatch: {metrics.rms}"
    assert abs(metrics.dc_offset) <= 2.0, f"DC mismatch: {metrics.dc_offset}"
    if np is not None:
        assert metrics.freq_hz is not None and 99.8 <= metrics.freq_hz <= 100.2, (
            f"Freq mismatch: {metrics.freq_hz}"
        )
        print("[PASS] Real-time DSP signal analyzer self-test")
        print(
            f"Freq={metrics.freq_hz:.2f} Hz | Peak=±{metrics.peak_amp:.1f} LSB | "
            f"RMS={metrics.rms:.1f} LSB | DC={metrics.dc_offset:+.2f} LSB | "
            f"Peak={metrics.peak_dbfs:.2f} dBFS"
        )
    else:
        print("[PASS] Time-domain DSP self-test (numpy not installed; FFT skipped)")

    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Real-time DSP GUI for the CIC UART packet stream."
    )
    parser.add_argument("--port", help="Optional COM port to connect automatically, e.g. COM3")
    parser.add_argument("--baud", type=int, default=115200, help="UART baud rate (default: 115200)")
    parser.add_argument(
        "--sample-rate",
        type=float,
        default=DEFAULT_SAMPLE_RATE,
        help=f"Nominal UART stream sample rate in samples/s (default: {DEFAULT_SAMPLE_RATE})",
    )
    parser.add_argument(
        "--fs-in",
        type=float,
        default=DEFAULT_FS_IN,
        help=f"Nominal CIC input sampling rate in Hz (default: {DEFAULT_FS_IN:g})",
    )
    parser.add_argument(
        "--decimation",
        type=int,
        default=DEFAULT_CIC_R,
        help=f"CIC decimation factor R (default: {DEFAULT_CIC_R})",
    )
    parser.add_argument(
        "--uart-div",
        type=int,
        default=DEFAULT_UART_SUBSAMPLE,
        help=f"UART display subsampling factor (default: {DEFAULT_UART_SUBSAMPLE})",
    )
    parser.add_argument(
        "--window",
        type=float,
        default=DEFAULT_WINDOW_SECONDS,
        help=f"Waveform time window in seconds (default: {DEFAULT_WINDOW_SECONDS}; GUI can select 20–1000 ms)",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run parser and DSP analyzer self-test and exit without opening the GUI",
    )
    args = parser.parse_args()

    if args.baud <= 0:
        parser.error("--baud must be positive")
    if args.sample_rate <= 0:
        parser.error("--sample-rate must be positive")
    if args.fs_in <= 0:
        parser.error("--fs-in must be positive")
    if args.decimation <= 0:
        parser.error("--decimation must be positive")
    if args.uart_div <= 0:
        parser.error("--uart-div must be positive")
    if args.window <= 0:
        parser.error("--window must be positive")
    return args


def main() -> int:
    args = parse_args()

    if args.self_test:
        return run_self_test()

    global FigureCanvasTkAgg, Figure
    try:
        import matplotlib

        matplotlib.use("TkAgg")
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg as Canvas
        from matplotlib.figure import Figure as MatplotlibFigure

        FigureCanvasTkAgg = Canvas
        Figure = MatplotlibFigure
    except ImportError:
        print(
            "Missing GUI dependency: matplotlib\n"
            "Install it with: python -m pip install matplotlib",
            file=sys.stderr,
        )
        return 1

    root = tk.Tk()
    CICUARTVisualizer(
        root=root,
        initial_port=args.port,
        baud_rate=args.baud,
        sample_rate=args.sample_rate,
        window_seconds=args.window,
        fs_in=args.fs_in,
        decimation=args.decimation,
        uart_div=args.uart_div,
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
