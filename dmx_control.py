#!/usr/bin/env python3
"""Set a DMX channel on an Enttec DMX USB Pro.

Usage:
    python3 dmx_set.py <level>        # level 0-255, e.g. 128
    python3 dmx_set.py <level>%       # or a percentage, e.g. 50%
"""
import sys
import serial

PORT = "/dev/ttyUSB0"
CHANNEL = 1          # DMX start address of the driver


def send_dmx(ser, channels):
    """channels: dict {channel_number (1-512): value (0-255)}"""
    data = bytearray(513)            # index 0 = start code 0x00
    for ch, val in channels.items():
        data[ch] = val
    n = len(data)
    ser.write(bytes([0x7E, 6, n & 0xFF, n >> 8]) + data + bytes([0xE7]))


def parse_level(arg):
    if arg.endswith("%"):
        pct = float(arg[:-1])
        if not 0 <= pct <= 100:
            raise ValueError("percentage must be 0-100")
        return round(pct * 255 / 100)
    level = int(arg)
    if not 0 <= level <= 255:
        raise ValueError("level must be 0-255")
    return level


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        level = parse_level(sys.argv[1])
    except ValueError as e:
        sys.exit(f"Invalid level '{sys.argv[1]}': {e}")

    with serial.Serial(PORT, baudrate=57600, timeout=1) as ser:
        send_dmx(ser, {CHANNEL: level})
    print(f"Channel {CHANNEL} set to {level}/255")