#!/usr/bin/env python3
"""Real-time CIC UART visualizer.

Receives packets using the CIC_DecimationV2 protocol:
    A5 5A DATA_LOW DATA_HIGH CHECKSUM

DATA is a signed 16-bit value sign-extended from the CIC's 12-bit output.
CHECKSUM is XOR of the first four bytes.

The serial reader runs in a background thread. Tkinter and Matplotlib updates
run only on the main GUI thread.& .\.venv\Scripts\python.exe .\main.py
"""

from __future__ import annotations

import argparse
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


HEADER = b"\xA5\x5A"
PACKET_LENGTH = 5
DEFAULT_SAMPLE_RATE = 1953.125
DEFAULT_WINDOW_SECONDS = 0.05
DISPLAY_WINDOW_OPTIONS_MS = (20, 50, 100, 250, 500, 1000)
MAX_DISPLAY_HISTORY_SECONDS = 1.5


@dataclass(frozen=True)
class ReceivedPacket:
    sample: int
    raw: bytes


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
    ) -> None:
        self.root = root
        self.sample_rate = sample_rate
        self.window_seconds = window_seconds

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
        # Keep enough history for the largest selectable display window.
        # The plot shows only the selected recent interval.
        max_history = max(100, int(self.sample_rate * MAX_DISPLAY_HISTORY_SECONDS))
        self.sample_history: deque[int] = deque(maxlen=max_history)

        self.connected = False
        self.last_sample: Optional[int] = None
        self.last_raw_packet = "—"
        self.rate_last_time = time.monotonic()
        self.rate_last_count = 0
        self.current_rate = 0.0

        self.root.title("CIC UART Monitor – Real-time Visualizer")
        self.root.geometry("1120x780")
        self.root.minsize(900, 650)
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

        style.configure("Title.TLabel", font=("Segoe UI", 17, "bold"))
        style.configure("MetricValue.TLabel", font=("Segoe UI", 15, "bold"))
        style.configure("MetricName.TLabel", font=("Segoe UI", 9))
        style.configure("Status.TLabel", font=("Segoe UI", 10, "bold"))

        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(outer)
        header.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(header, text="CIC UART Monitor", style="Title.TLabel").pack(side=tk.LEFT)
        ttk.Label(
            header,
            text="A5 5A | DATA | XOR",
            font=("Consolas", 10),
        ).pack(side=tk.RIGHT, padx=4)

        # Connection controls.
        connection = ttk.LabelFrame(outer, text="Serial connection", padding=10)
        connection.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(connection, text="COM port").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.port_var = tk.StringVar(value=initial_port or "")
        self.port_combo = ttk.Combobox(
            connection,
            textvariable=self.port_var,
            width=16,
            state="readonly",
        )
        self.port_combo.grid(row=0, column=1, padx=(0, 10), sticky="w")

        self.refresh_button = ttk.Button(
            connection, text="Refresh", command=self.refresh_ports
        )
        self.refresh_button.grid(row=0, column=2, padx=(0, 16))

        ttk.Label(connection, text="Baud rate").grid(row=0, column=3, sticky="w", padx=(0, 6))
        self.baud_var = tk.StringVar(value=str(baud_rate))
        self.baud_combo = ttk.Combobox(
            connection,
            textvariable=self.baud_var,
            values=("9600", "19200", "38400", "57600", "115200", "230400", "460800"),
            width=12,
        )
        self.baud_combo.grid(row=0, column=4, padx=(0, 12), sticky="w")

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
        connection.columnconfigure(6, weight=1)

        # Live statistics.
        metrics = ttk.LabelFrame(outer, text="Live statistics", padding=8)
        metrics.pack(fill=tk.X, pady=(0, 10))

        self.metric_vars: dict[str, tk.StringVar] = {}
        metric_specs = [
            ("packets", "Valid packets", "0"),
            ("rate", "Packet rate", "0.0 pkt/s"),
            ("sample", "Latest sample", "—"),
            ("checksum", "Checksum errors", "0"),
            ("format", "Format errors", "0"),
            ("discarded", "Discarded bytes", "0"),
            ("queue_drops", "GUI queue drops", "0"),
        ]

        for column, (key, label, initial) in enumerate(metric_specs):
            cell = ttk.Frame(metrics, padding=(8, 3))
            cell.grid(row=0, column=column, sticky="nsew")
            ttk.Label(cell, text=label, style="MetricName.TLabel").pack(anchor="w")
            variable = tk.StringVar(value=initial)
            self.metric_vars[key] = variable
            ttk.Label(cell, textvariable=variable, style="MetricValue.TLabel").pack(anchor="w")
            metrics.columnconfigure(column, weight=1)

        # Plot area.
        plot_frame = ttk.LabelFrame(outer, text="Real-time waveform", padding=8)
        plot_frame.pack(fill=tk.BOTH, expand=True)

        self.figure = Figure(figsize=(10, 4.8), dpi=100, tight_layout=True)
        self.axes = self.figure.add_subplot(111)
        self.axes.set_title("Recent CIC output samples", pad=10, fontsize=12, fontweight="semibold")
        self.axes.set_xlabel("Time before latest sample (ms)")
        self.axes.set_ylabel("Amplitude (signed 12-bit LSB)")
        self.axes.set_xlim(-self.window_seconds * 1000.0, 0)
        self.axes.set_ylim(-1100, 1100)
        self.axes.set_yticks(range(-1000, 1001, 250))
        self.axes.grid(True, which="major", alpha=0.24, linewidth=0.7)
        self.axes.axhline(0, color="#64748B", linewidth=0.9, alpha=0.65)
        (self.signal_line,) = self.axes.plot(
            [], [],
            color="#087F5B",
            linewidth=1.0,
            marker="o",
            markersize=2.4,
            markeredgewidth=0,
            antialiased=True,
        )

        self.canvas = FigureCanvasTkAgg(self.figure, master=plot_frame)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.pack(fill=tk.BOTH, expand=True)
        self.canvas.draw()

        plot_controls = ttk.Frame(plot_frame)
        plot_controls.pack(fill=tk.X, pady=(7, 0))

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
            width=10,
            state="readonly",
        )
        self.window_combo.pack(side=tk.LEFT, padx=(0, 12))
        self.window_combo.bind("<<ComboboxSelected>>", self.on_window_change)

        self.plot_info_var = tk.StringVar()
        ttk.Label(
            plot_controls,
            textvariable=self.plot_info_var,
        ).pack(side=tk.LEFT)
        self._update_plot_info()

        ttk.Button(
            plot_controls,
            text="Clear plot",
            command=self.clear_plot,
        ).pack(side=tk.RIGHT)

        footer = ttk.Label(
            outer,
            text="Packet: A5 5A DATA_LOW DATA_HIGH XOR  |  UART: 8-N-1",
            foreground="#666666",
        )
        footer.pack(fill=tk.X, pady=(7, 0))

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
        self.current_rate = 0.0
        self.rate_last_time = time.monotonic()
        self.rate_last_count = 0
        self._refresh_metrics()
        self._redraw_plot()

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
                # Capture final parser counters before leaving the reader thread.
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

        # Drain all currently queued packets. At the target rate, this is
        # normally around 100 samples per 50 ms GUI update.
        while drained < 20000:
            try:
                packet = self.packet_queue.get_nowait()
            except queue.Empty:
                break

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

        self._refresh_metrics(stats)

        if new_data:
            self._redraw_plot()

        if stats["error"] and self.connected:
            error_text = stats["error"]
            self.disconnect_serial(update_status=False)
            self.status_var.set(f"Serial error: {error_text}")
            self.status_label.configure(foreground="#B91C1C")

        self.root.after(50, self.update_gui)

    def _refresh_metrics(self, stats: Optional[dict] = None) -> None:
        if stats is None:
            with self.stats_lock:
                stats = dict(self.reader_stats)

        self.metric_vars["packets"].set(f"{stats['valid_packets']:,}")
        self.metric_vars["rate"].set(f"{self.current_rate:,.1f} pkt/s")
        self.metric_vars["sample"].set(
            f"{self.last_sample:d}" if self.last_sample is not None else "—"
        )
        self.metric_vars["checksum"].set(f"{stats['checksum_errors']:,}")
        self.metric_vars["format"].set(f"{stats['format_errors']:,}")
        self.metric_vars["discarded"].set(f"{stats['discarded_bytes']:,}")
        self.metric_vars["queue_drops"].set(f"{stats['queue_drops']:,}")

    def _redraw_plot(self) -> None:
        values = list(self.sample_history)
        if not values:
            self.signal_line.set_data([], [])
            self.canvas.draw_idle()
            return

        count = len(values)
        x_values = [
            (index - count + 1) / self.sample_rate
            for index in range(count)
        ]

        # Convert sample indices to milliseconds. The deque contains the
        # most recent samples; the x-axis ends at the newest sample (0 ms).
        x_values_ms = [x * 1000.0 for x in x_values]
        self.signal_line.set_data(x_values_ms, values)
        self.axes.set_xlim(-self.window_seconds * 1000.0, 0)
        self.canvas.draw_idle()

    @staticmethod
    def _window_label(seconds: float) -> str:
        milliseconds = seconds * 1000.0
        if abs(milliseconds - round(milliseconds)) < 1e-6:
            return f"{int(round(milliseconds))} ms"
        return f"{milliseconds:g} ms"

    def _update_plot_info(self) -> None:
        cycles = self.window_seconds * 100.0
        self.plot_info_var.set(
            f"{self.sample_rate:.1f} samples/s  |  "
            f"{self.window_seconds * 1000.0:g} ms  (~{cycles:.1f} cycles at 100 Hz)"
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
        self._redraw_plot()

    def clear_plot(self) -> None:
        self.sample_history.clear()
        self._redraw_plot()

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
# Parser self-test (does not require a serial port or GUI window)
# -----------------------------------------------------------------------------
def make_test_packet(sample: int) -> bytes:
    if not -2048 <= sample <= 2047:
        raise ValueError("Sample must fit in signed 12-bit range")

    raw = sample & 0xFFFF
    packet = bytearray((0xA5, 0x5A, raw & 0xFF, (raw >> 8) & 0xFF))
    packet.append(packet[0] ^ packet[1] ^ packet[2] ^ packet[3])
    return bytes(packet)


def run_self_test() -> int:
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
    print("Sign extension : valid")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Real-time GUI for the CIC UART packet stream."
    )
    parser.add_argument("--port", help="Optional COM port to connect automatically, e.g. COM3")
    parser.add_argument("--baud", type=int, default=115200, help="UART baud rate (default: 115200)")
    parser.add_argument(
        "--sample-rate",
        type=float,
        default=DEFAULT_SAMPLE_RATE,
        help=f"Nominal sample rate in samples/s (default: {DEFAULT_SAMPLE_RATE})",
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
        help="Run parser self-test and exit without opening the GUI",
    )
    args = parser.parse_args()

    if args.baud <= 0:
        parser.error("--baud must be positive")
    if args.sample_rate <= 0:
        parser.error("--sample-rate must be positive")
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
    except ImportError as exc:
        print(
            "Missing GUI dependency: matplotlib\n"
            "Install it with: python -m pip install matplotlib",
            file=sys.stderr,
        )
        return 1

    root = tk.Tk()
    app = CICUARTVisualizer(
        root=root,
        initial_port=args.port,
        baud_rate=args.baud,
        sample_rate=args.sample_rate,
        window_seconds=args.window,
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
