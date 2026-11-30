#!/usr/bin/env python3
"""Numeric serial isolation test. Does not open cameras or send JSON.

ESP32 sends a line containing only ASCII 1; host replies with raw ASCII 2.
Optional --probe sends 2 every five seconds even without an IR trigger.
Stop the camera worker and close Serial Monitor before running this script.
"""
import argparse
import time
import serial


def reply_if_trigger(port, line):
    if line.strip() != b"1":
        return False
    count = port.write(b"2")
    port.flush()
    if count != 1:
        raise serial.SerialException("Short write sending ASCII 2")
    print("[HOST_TX] Received 1; sent ASCII 2 (hex=32, exactly 1 byte)", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--probe", action="store_true", help="Also send ASCII 2 every 5 seconds")
    args = parser.parse_args()
    try:
        with serial.Serial(args.port, 115200, timeout=0.2, write_timeout=2,
                           bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                           stopbits=serial.STOPBITS_ONE, xonxoff=False,
                           rtscts=False, dsrdtr=False, exclusive=True) as port:
            print(f"[HOST] {args.port} 115200 8N1; only ASCII 2 is transmitted", flush=True)
            print("[HOST] Wait for ESP32 boot, then place object near IR sensor", flush=True)
            pending = bytearray()
            discard = False
            next_probe = time.monotonic() + 5
            while True:
                chunk = port.read(port.in_waiting or 1)
                for byte in chunk:
                    if byte == 10:
                        if not discard:
                            line = bytes(pending)
                            print("ESP32 -> " + line.decode("utf-8", errors="replace").rstrip(), flush=True)
                            reply_if_trigger(port, line)
                        pending.clear()
                        discard = False
                    elif not discard:
                        if len(pending) >= 4096:
                            pending.clear()
                            discard = True
                            print("[WARN] Oversized line discarded", flush=True)
                        else:
                            pending.append(byte)
                if args.probe and time.monotonic() >= next_probe:
                    if port.write(b"2") != 1:
                        raise serial.SerialException("Short probe write")
                    port.flush()
                    print("[HOST_TX] Idle probe: ASCII 2 (hex=32, exactly 1 byte)", flush=True)
                    next_probe = time.monotonic() + 5
    except KeyboardInterrupt:
        print("\n[HOST] Stopped")
    except (serial.SerialException, OSError) as exc:
        print(f"[ERROR] {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
