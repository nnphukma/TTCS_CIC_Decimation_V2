
import argparse
import sys
import time
import serial
EXPECTED_MESSAGE = b"UART_TEST\r\n"
def receive_test(port: str, baudrate: int, timeout: float) -> bool:
    print("======================================")
    print("UART TX Hardware Test")
    print("======================================")
    print(f"COM port : {port}")
    print(f"Baud rate: {baudrate}")
    print(f"Expected : {EXPECTED_MESSAGE!r}")
    print()
    print("Waiting for FPGA data...")

    received = bytearray()
    start_time = time.monotonic()

    try:
        with serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.2
        ) as ser:

            ser.reset_input_buffer()

            while time.monotonic() - start_time < timeout:
                chunk = ser.read(ser.in_waiting or 1)

                if chunk:
                    received.extend(chunk)

                    if EXPECTED_MESSAGE in received:
                        print("\n[PASS] Expected message received!")
                        print(f"Data : {EXPECTED_MESSAGE!r}")
                        print(f"Hex  : {EXPECTED_MESSAGE.hex(' ')}")
                        print(f"Bytes: {len(EXPECTED_MESSAGE)}")
                        return True

                    # Keep the receive buffer bounded
                    if len(received) > 4096:
                        received = received[-1024:]

            print("\n[FAIL] Timeout: expected message not received.")
            print(f"Received bytes: {received!r}")
            print(f"Received hex  : {received.hex(' ')}")
            return False

    except serial.SerialException as error:
        print(f"\n[ERROR] Serial port error: {error}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Receive and verify UART data from Arty A7."
    )

    parser.add_argument(
        "--port",
        required=True,
        help="Serial port, e.g. COM5"
    )

    parser.add_argument(
        "--baud",
        type=int,
        default=115200,
        help="UART baud rate (default: 115200)"
    )

    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="Receive timeout in seconds (default: 10)"
    )

    args = parser.parse_args()

    success = receive_test(
        port=args.port,
        baudrate=args.baud,
        timeout=args.timeout
    )

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
