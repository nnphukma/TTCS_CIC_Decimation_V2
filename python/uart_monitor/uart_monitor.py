
#!/usr/bin/env python3
"""
UART Monitor for CIC_DecimationV2.

Packet format:
    A5 5A DATA_LOW DATA_HIGH CHECKSUM

DATA:
    Signed 16-bit value, sign-extended from CIC 12-bit output.

CHECKSUM:
    XOR of the first four bytes.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass


HEADER = b"\xA5\x5A"
PACKET_LENGTH = 5


# =============================================================
# Packet data structure
# =============================================================
@dataclass(frozen=True)
class ReceivedPacket:
    sample: int
    raw: bytes


# =============================================================
# UART Packet Parser
# =============================================================
class PacketParser:
    """Incremental parser for UART byte streams."""

    def __init__(self) -> None:
        self.buffer = bytearray()

        self.valid_packets = 0
        self.checksum_errors = 0
        self.format_errors = 0
        self.discarded_bytes = 0

    def feed(
        self,
        data: bytes,
        max_packets: int = 0
    ) -> list[ReceivedPacket]:
        """
        Feed incoming serial bytes into the parser.

        max_packets:
            Maximum number of valid packets to return.
            0 means unlimited.

        Unprocessed bytes remain in the parser buffer.
        """

        self.buffer.extend(data)

        packets: list[ReceivedPacket] = []

        while True:

            if max_packets > 0 and len(packets) >= max_packets:
                break

            # -------------------------------------------------
            # 1. Find packet header A5 5A
            # -------------------------------------------------
            header_pos = self.buffer.find(HEADER)

            if header_pos < 0:

                # Preserve trailing A5 in case the next chunk
                # starts with 5A.
                keep_prefix = (
                    bool(self.buffer)
                    and self.buffer[-1] == HEADER[0]
                )

                keep = (
                    self.buffer[-1:]
                    if keep_prefix
                    else b""
                )

                self.discarded_bytes += (
                    len(self.buffer) - len(keep)
                )

                self.buffer[:] = keep
                break

            # Discard bytes before the header.
            if header_pos > 0:
                self.discarded_bytes += header_pos
                del self.buffer[:header_pos]

            # -------------------------------------------------
            # 2. Wait for a complete packet
            # -------------------------------------------------
            if len(self.buffer) < PACKET_LENGTH:
                break

            frame = bytes(self.buffer[:PACKET_LENGTH])

            # -------------------------------------------------
            # 3. Check XOR checksum
            # -------------------------------------------------
            expected_checksum = (
                frame[0]
                ^ frame[1]
                ^ frame[2]
                ^ frame[3]
            )

            if frame[4] != expected_checksum:

                self.checksum_errors += 1
                self.discarded_bytes += 1

                # Advance one byte and search for next header.
                del self.buffer[0]
                continue

            # -------------------------------------------------
            # 4. Check 12-bit to 16-bit sign extension
            # -------------------------------------------------
            sign_bit = (frame[3] >> 3) & 0x01

            expected_upper_nibble = (
                0xF0 if sign_bit else 0x00
            )

            if (frame[3] & 0xF0) != expected_upper_nibble:

                self.format_errors += 1
                self.discarded_bytes += 1

                del self.buffer[0]
                continue

            # -------------------------------------------------
            # 5. Decode signed 16-bit sample
            # -------------------------------------------------
            sample = int.from_bytes(
                frame[2:4],
                byteorder="little",
                signed=True
            )

            packets.append(
                ReceivedPacket(
                    sample=sample,
                    raw=frame
                )
            )

            self.valid_packets += 1

            # Remove the complete packet.
            del self.buffer[:PACKET_LENGTH]

        return packets


# =============================================================
# Local packet generator for self-test
# =============================================================
def make_test_packet(sample: int) -> bytes:
    """Create a packet using the FPGA's 12-bit signed format."""

    if not -2048 <= sample <= 2047:
        raise ValueError(
            "Sample must fit in signed 12-bit range."
        )

    value16 = sample & 0xFFFF

    packet = bytearray([
        0xA5,
        0x5A,
        value16 & 0xFF,
        (value16 >> 8) & 0xFF,
    ])

    packet.append(
        packet[0]
        ^ packet[1]
        ^ packet[2]
        ^ packet[3]
    )

    return bytes(packet)


# =============================================================
# Parser self-test
# =============================================================
def run_self_test() -> int:

    expected_samples = [
        0, 297, 584, 2047,
        -1, -123, -2048
    ]

    valid_frames = [
        make_test_packet(value)
        for value in expected_samples
    ]

    # Intentionally corrupt one packet.
    corrupted = bytearray(make_test_packet(1234))
    corrupted[4] ^= 0x01

    stream = (
        b"\x00\x33"
        + b"".join(valid_frames[:3])
        + bytes(corrupted)
        + b"".join(valid_frames[3:])
    )

    parser = PacketParser()
    decoded = []

    # Simulate irregular serial read chunks.
    chunks = (
        stream[:1],
        stream[1:8],
        stream[8:19],
        stream[19:]
    )

    for chunk in chunks:
        decoded.extend(parser.feed(chunk))

    actual_samples = [
        packet.sample for packet in decoded
    ]

    if actual_samples != expected_samples:
        print("[FAIL] Decoded samples do not match.")
        print(f"Expected: {expected_samples}")
        print(f"Actual  : {actual_samples}")
        return 1

    if parser.valid_packets != 7:
        print(
            f"[FAIL] Expected 7 valid packets, "
            f"got {parser.valid_packets}."
        )
        return 1

    if parser.checksum_errors != 1:
        print(
            f"[FAIL] Expected 1 checksum error, "
            f"got {parser.checksum_errors}."
        )
        return 1

    if parser.format_errors != 0:
        print(
            f"[FAIL] Unexpected format errors: "
            f"{parser.format_errors}."
        )
        return 1

    print("[PASS] UART packet parser self-test")
    print(f"Valid packets   : {parser.valid_packets}")
    print(f"Checksum errors : {parser.checksum_errors}")
    print(f"Decoded samples : {actual_samples}")
    print("Sign extension : valid")

    return 0


# =============================================================
# Real UART Monitor
# =============================================================
def run_monitor(args: argparse.Namespace) -> int:

    try:
        import serial

    except ImportError:
        print(
            "Missing dependency: pyserial\n"
            "Install with: python -m pip install pyserial",
            file=sys.stderr
        )
        return 1

    parser = PacketParser()

    packet_count = 0
    last_sample = None

    # Timing starts only after COM connection is established.
    start_time = None
    report_time = None

    previous_report_count = 0

    print("================================================")
    print("CIC UART Monitor")
    print("================================================")
    print(f"Port       : {args.port}")
    print(f"Baud rate  : {args.baud}")
    print("Format     : 8-N-1")
    print("Packet     : A5 5A DATA_LOW DATA_HIGH CHECKSUM")

    if args.max_packets > 0:
        print(f"Max packets: {args.max_packets}")

    print("Press Ctrl+C to stop.")
    print()

    try:
        with serial.Serial(
            port=args.port,
            baudrate=args.baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.2
        ) as ser:

            # Clear stale data from previous sessions.
            ser.reset_input_buffer()

            print("[CONNECTED] Serial port opened successfully.")

            # -------------------------------------------------
            # Start measurement after successful connection.
            # -------------------------------------------------
            start_time = time.monotonic()
            report_time = start_time
            previous_report_count = packet_count

            while True:

                # Calculate how many packets remain.
                if args.max_packets > 0:

                    remaining = (
                        args.max_packets - packet_count
                    )

                    if remaining <= 0:
                        break

                else:
                    remaining = 0

                # -------------------------------------------------
                # Read serial data
                # -------------------------------------------------
                chunk = ser.read(
                    ser.in_waiting or 1
                )

                if chunk:

                    received_packets = parser.feed(
                        chunk,
                        max_packets=remaining
                    )

                    for packet in received_packets:

                        packet_count += 1
                        last_sample = packet.sample

                        if args.verbose:

                            hex_data = " ".join(
                                f"{byte:02X}"
                                for byte in packet.raw
                            )

                            print(
                                f"Packet {packet_count:08d} | "
                                f"sample={packet.sample:6d} | "
                                f"{hex_data}"
                            )

                # -------------------------------------------------
                # Stop exactly at max_packets.
                # -------------------------------------------------
                if (
                    args.max_packets > 0
                    and packet_count >= args.max_packets
                ):
                    break

                # -------------------------------------------------
                # Periodic terminal status
                # -------------------------------------------------
                now = time.monotonic()

                if (
                    not args.verbose
                    and now - report_time >= 0.5
                ):

                    elapsed = now - report_time

                    interval_packets = (
                        packet_count - previous_report_count
                    )

                    rate = (
                        interval_packets / elapsed
                        if elapsed > 0
                        else 0.0
                    )

                    sample_text = (
                        f"{last_sample:6d}"
                        if last_sample is not None
                        else "   ---"
                    )

                    status = (
                        f"Packets: {packet_count:8d} | "
                        f"Rate: {rate:7.1f} pkt/s | "
                        f"Last sample: {sample_text} | "
                        f"Checksum errors: {parser.checksum_errors} | "
                        f"Format errors: {parser.format_errors} | "
                        f"Discarded bytes: {parser.discarded_bytes}"
                    )

                    print(
                        status,
                        end="\r",
                        flush=True
                    )

                    report_time = now
                    previous_report_count = packet_count

    except KeyboardInterrupt:

        print("\n[STOPPED] User interrupted the monitor.")

        # Ctrl+C before a successful COM connection.
        if start_time is None:
            return 130

    except serial.SerialException as error:

        print(
            f"\n[ERROR] Serial port: {error}",
            file=sys.stderr
        )
        return 1

    # =========================================================
    # Summary
    # =========================================================
    elapsed_total = max(
        time.monotonic() - start_time,
        1e-9
    )

    if not args.verbose:
        print()

    print()
    print("================================================")
    print("UART Monitor Summary")
    print("================================================")

    print(f"Valid packets   : {packet_count}")

    print(
        f"Average rate    : "
        f"{packet_count / elapsed_total:.1f} pkt/s"
    )

    print(f"Checksum errors : {parser.checksum_errors}")
    print(f"Format errors   : {parser.format_errors}")
    print(f"Discarded bytes : {parser.discarded_bytes}")

    print(
        f"Last sample     : "
        f"{last_sample if last_sample is not None else 'N/A'}"
    )

    return 0


# =============================================================
# Main
# =============================================================
def main() -> int:

    arg_parser = argparse.ArgumentParser(
        description="Receive and decode CIC UART packets."
    )

    arg_parser.add_argument(
        "--port",
        help="Serial port, for example COM3."
    )

    arg_parser.add_argument(
        "--baud",
        type=int,
        default=115200,
        help="UART baud rate (default: 115200)."
    )

    arg_parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print every received packet."
    )

    arg_parser.add_argument(
        "--max-packets",
        type=int,
        default=0,
        help="Stop after N valid packets. 0 means continuous."
    )

    arg_parser.add_argument(
        "--self-test",
        action="store_true",
        help="Test parser without a serial port."
    )

    args = arg_parser.parse_args()

    if args.self_test:
        return run_self_test()

    if not args.port:
        arg_parser.error(
            "--port is required unless --self-test is used."
        )

    if args.baud <= 0:
        arg_parser.error("--baud must be positive.")

    if args.max_packets < 0:
        arg_parser.error(
            "--max-packets cannot be negative."
        )

    return run_monitor(args)


if __name__ == "__main__":
    raise SystemExit(main())
