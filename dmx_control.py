#!/usr/bin/env python3
"""Set a DMX channel on an Enttec DMX USB Pro, or play a sequence of levels.

Usage:
    python3 dmx_set.py <level>              # level 0-255, e.g. 128
    python3 dmx_set.py <level>%             # or a percentage, e.g. 50%
    python3 dmx_set.py <sequence.csv>       # play a sequence file
    python3 dmx_set.py <sequence.csv> --dry-run   # check the file, no DMX output

Sequence file (CSV, lines starting with # are comments):
    level,hold_s,label
    255,60,L0_ground_truth
    25%,30,L1
    8,enter,L5          # hold_s = "enter": wait for Enter before next step
"""
import argparse
import csv
import os
import sys
import time
from datetime import datetime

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
    arg = arg.strip()
    if arg.endswith("%"):
        pct = float(arg[:-1])
        if not 0 <= pct <= 100:
            raise ValueError("percentage must be 0-100")
        return round(pct * 255 / 100)
    level = int(arg)
    if not 0 <= level <= 255:
        raise ValueError("level must be 0-255")
    return level


def parse_hold(arg):
    arg = arg.strip().lower()
    if arg == "enter":
        return None                  # None = wait for Enter
    hold = float(arg)
    if hold < 0:
        raise ValueError("hold_s must be >= 0")
    return hold


def load_sequence(path):
    """Return a list of (level, hold_s or None, label). Raises ValueError on bad rows."""
    with open(path, newline="") as f:
        lines = [(i, ln) for i, ln in enumerate(f, 1)
                 if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise ValueError("file contains no steps")

    reader = csv.DictReader((ln for _, ln in lines), skipinitialspace=True)
    if not reader.fieldnames or not {"level", "hold_s"} <= {h.strip() for h in reader.fieldnames}:
        raise ValueError("header must contain 'level' and 'hold_s' (and optionally 'label')")
    print('Header:', reader.fieldnames)

    steps = []
    for (lineno, _), row in zip(lines[1:], reader):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        try:
            level = parse_level(row["level"])
            hold = parse_hold(row["hold_s"])
        except (ValueError, KeyError) as e:
            raise ValueError(f"line {lineno}: {e}") from None
        steps.append((level, hold, row.get("label") or f"step{len(steps) + 1}"))
    if not steps:
        raise ValueError("file contains a header but no steps")
    return steps


def log(msg):
    print(f"[{datetime.now().isoformat(timespec='seconds')}] {msg}", flush=True)


def play(steps, ser):
    total = len(steps)
    for i, (level, hold, label) in enumerate(steps, 1):
        if ser:
            send_dmx(ser, {CHANNEL: level})
        if hold is None:
            log(f"{i}/{total} {label}: level {level}/255 — press Enter to continue")
            input()
        else:
            log(f"{i}/{total} {label}: level {level}/255 — holding {hold:g} s")
            time.sleep(hold)
    log("Sequence finished (last level stays on)")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="level (0-255 or N%%) or path to a sequence CSV")
    ap.add_argument("--dry-run", action="store_true",
                    help="parse and print the sequence without sending DMX")
    args = ap.parse_args()

    if os.path.isfile(args.target):
        try:
            steps = load_sequence(args.target)
        except ValueError as e:
            sys.exit(f"Error in {args.target}: {e}")
        timed = sum(h for _, h, _ in steps if h is not None)
        log(f"Loaded {len(steps)} steps from {args.target} "
            f"(timed holds total {timed:g} s)")
    else:
        try:
            steps = [(parse_level(args.target), 0, "single")]
        except ValueError as e:
            sys.exit(f"Invalid level '{args.target}' (and no such file): {e}")

    if args.dry_run:
        for level, hold, label in steps:
            print(f"  {label:<20} level {level:>3}  hold {'Enter' if hold is None else f'{hold:g} s'}")
        return

    import serial
    try:
        with serial.Serial(PORT, baudrate=57600, timeout=1) as ser:
            if len(steps) == 1 and steps[0][2] == "single":
                send_dmx(ser, {CHANNEL: steps[0][0]})
                print(f"Channel {CHANNEL} set to {steps[0][0]}/255")
            else:
                play(steps, ser)
    except KeyboardInterrupt:
        log("Interrupted — light stays at the last level sent")


if __name__ == "__main__":
    main()