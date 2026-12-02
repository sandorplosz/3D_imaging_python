#!/usr/bin/env python3
"""
Light-level sweep capture for the Nikon Z9 with DMX-dimmed lighting.

For each light level L in LIGHT_LEVELS:
    1. set light to MAX, wait X seconds        (resets the lamps/eyes to a known state)
       set light to 0,   wait X seconds
    2. set light to L,   wait Y seconds        (let the drivers settle)
    3. for each camera setting:
           apply setting, take photo, download it, wait Y seconds

Every event (DMX change, capture start/end) is logged with a timestamp to a CSV,
so you can pick out matching frames from the Canon MS-500 video afterwards.

Hardware: Enttec DMX USB Pro (serial protocol, via pyserial) + Nikon Z9 over USB (gphoto2).

Install:
    pip install pyserial gphoto2          # gphoto2 = python bindings, needs libgphoto2

Usage:
    python capture_light_sweep.py --pose 017          # real run, file names start with "017_"
    python capture_light_sweep.py --pose 017 --dry-run   # no hardware, just prints the sequence
"""

import argparse
import csv
import os
import sys
import time
from datetime import datetime

# =============================================================================
# CONFIGURATION — edit these
# =============================================================================

# Light levels to iterate through, in DMX units (0..255 for 8-bit, 0..65535 for 16-bit).
LIGHT_LEVELS = [255, 242, 230, 217, 204, 191, 178, 166, 153, 140, 94, 76, 51, 26]

DMX_16BIT = False                 # True if your drivers use 16-bit (coarse+fine) channels
DMX_MAX = 65535 if DMX_16BIT else 255

X_WAIT_AT_MAX = 0.5               # 'X': seconds to hold at max before each level
Y_WAIT = 0.5                      # 'Y': seconds to settle after setting L, and after each photo

# DMX start channels (1-based) of the lamps that should all follow the same level.
# In 16-bit mode each lamp uses channel N (coarse) and N+1 (fine).
DMX_CHANNELS = [1]

DMX_PORT = "/dev/ttyUSB0"         # Enttec DMX USB Pro serial device

# Nikon settings to shoot at every light level. Keys must be gphoto2 config names,
# values must match what `gphoto2 --get-config <name>` lists as choices.
CAMERA_SETTINGS = [
    {"shutterspeed": "1/20",  "iso": "100"},
    {"shutterspeed": "1/200", "iso": "320"},
]

# Image quality to set on the camera at start-up (gphoto2 config "imagequality").
# For both files use the RAW+JPEG choice, e.g. "NEF+Fine"; check the exact string with
# `gphoto2 --get-config imagequality`. None = keep whatever is set on the camera.
IMAGE_QUALITY = "NEF+Fine"

# How long to wait after a capture for the camera to announce the second file (RAW+JPEG).
EXTRA_FILE_TIMEOUT = 3.0

OUTPUT_DIR = "captures"

# Level to leave the lights at when the sweep finishes (None = leave at last level).
FINAL_LEVEL = DMX_MAX

# =============================================================================
# DMX — Enttec DMX USB Pro
# =============================================================================

class EnttecDMXPro:
    """Minimal driver for the Enttec DMX USB Pro ("Output Only Send DMX Packet", label 6).
    The widget keeps re-transmitting the last frame, so we only send on change."""

    START, END, LABEL_SEND_DMX = 0x7E, 0xE7, 6

    def __init__(self, port):
        import serial
        self.ser = serial.Serial(port, baudrate=57600, timeout=1)
        self.universe = bytearray(512)

    def _send(self):
        payload = bytes([0]) + bytes(self.universe)        # DMX start code 0 + 512 slots
        n = len(payload)
        packet = bytes([self.START, self.LABEL_SEND_DMX, n & 0xFF, n >> 8]) + payload + bytes([self.END])
        self.ser.write(packet)
        self.ser.flush()

    def set_level(self, channels, value, sixteen_bit=False):
        for ch in channels:
            i = ch - 1
            if sixteen_bit:
                self.universe[i] = (value >> 8) & 0xFF
                self.universe[i + 1] = value & 0xFF
            else:
                self.universe[i] = value & 0xFF
        self._send()

    def close(self):
        self.ser.close()


class FakeDMX:
    def set_level(self, channels, value, sixteen_bit=False):
        print(f"    [DMX] channels {channels} -> {value}")

    def close(self):
        pass

# =============================================================================
# CAMERA — Nikon Z9 via gphoto2
# =============================================================================

class GPhotoCamera:
    def __init__(self):
        import gphoto2 as gp
        self.gp = gp
        self.cam = gp.Camera()
        self.cam.init()

    def apply(self, setting: dict):
        cfg = self.cam.get_config()
        for name, value in setting.items():
            node = cfg.get_child_by_name(name)
            node.set_value(value)
        self.cam.set_config(cfg)

    def set_image_quality(self, quality):
        self.apply({"imagequality": quality})

    def _download(self, folder, name, path_stem):
        gp = self.gp
        path = path_stem + os.path.splitext(name)[1].lower()
        self.cam.file_get(folder, name, gp.GP_FILE_TYPE_NORMAL).save(path)
        try:
            self.cam.file_delete(folder, name)
        except gp.GPhoto2Error:
            pass                               # fine if it only lived in camera RAM
        return path

    def capture(self, path_stem):
        """Capture and download every file the shot produces (one, or two for RAW+JPEG)
        to path_stem + extension, deleting them from the camera. Returns the list of paths."""
        gp = self.gp
        fp = self.cam.capture(gp.GP_CAPTURE_IMAGE)
        paths = [self._download(fp.folder, fp.name, path_stem)]

        # With RAW+JPEG, capture() returns only the first file; the other one
        # arrives as a FILE_ADDED event shortly after.
        deadline = time.time() + EXTRA_FILE_TIMEOUT
        while time.time() < deadline:
            ev_type, ev_data = self.cam.wait_for_event(200)
            if ev_type == gp.GP_EVENT_FILE_ADDED:
                paths.append(self._download(ev_data.folder, ev_data.name, path_stem))
                if len(paths) >= 2:
                    break
        return paths

    def close(self):
        self.cam.exit()


class FakeCamera:
    def set_image_quality(self, quality):
        print(f"    [CAM] imagequality -> {quality}")

    def apply(self, setting):
        print(f"    [CAM] apply {setting}")

    def capture(self, path_stem):
        paths = [path_stem + ".nef", path_stem + ".jpg"]
        print(f"    [CAM] capture -> {paths}")
        return paths

    def close(self):
        pass

# =============================================================================
# HELPERS
# =============================================================================

def setting_tag(setting):
    ss = setting.get("shutterspeed", "na").replace("/", "-")
    iso = setting.get("iso", "na")
    return f"{ss}s_ISO{iso}"


def wait(seconds, dry_run):
    if dry_run:
        print(f"    wait {seconds:.1f}s")
    else:
        time.sleep(seconds)


class EventLog:
    def __init__(self, path):
        new = not os.path.exists(path)
        self.f = open(path, "a", newline="")
        self.w = csv.writer(self.f)
        if new:
            self.w.writerow(["unix_time", "iso_time", "pose", "event", "dmx_level", "setting", "file"])

    def log(self, pose, event, level="", setting="", file=""):
        t = time.time()
        self.w.writerow([f"{t:.3f}", datetime.fromtimestamp(t).isoformat(timespec="milliseconds"),
                         pose, event, level, setting, file])
        self.f.flush()

    def close(self):
        self.f.close()

# =============================================================================
# MAIN SWEEP
# =============================================================================

def run_sweep(pose, prefix, dmx, cam, log, dry_run):
    for level in LIGHT_LEVELS:
        print(f"\n=== Light level {level} ===")

        # 1. max, wait X
        dmx.set_level(DMX_CHANNELS, DMX_MAX, DMX_16BIT)
        log.log(pose, "dmx_set_max", DMX_MAX)
        wait(X_WAIT_AT_MAX, dry_run)

        # 1b. off, wait X
        dmx.set_level(DMX_CHANNELS, 0, DMX_16BIT)
        log.log(pose, "dmx_set_off", 0)
        wait(X_WAIT_AT_MAX, dry_run)

        # 2. level L, wait Y
        dmx.set_level(DMX_CHANNELS, level, DMX_16BIT)
        log.log(pose, "dmx_set_level", level)
        wait(Y_WAIT, dry_run)

        # 3. each camera setting: photo, wait Y
        for setting in CAMERA_SETTINGS:
            tag = setting_tag(setting)
            cam.apply(setting)
            stem = os.path.join(OUTPUT_DIR, f"{prefix}L{level:05d}_{tag}")
            log.log(pose, "capture_start", level, tag)
            paths = cam.capture(stem)
            log.log(pose, "capture_end", level, tag, ";".join(paths))
            print(f"    saved {', '.join(paths)}")
            wait(Y_WAIT, dry_run)

    if FINAL_LEVEL is not None:
        dmx.set_level(DMX_CHANNELS, FINAL_LEVEL, DMX_16BIT)
        log.log(pose, "dmx_final", FINAL_LEVEL)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pose", required=True, help="pose label used in file names, e.g. 017 or rot12_elev2")
    ap.add_argument("--dry-run", action="store_true", help="no hardware; print the sequence instead")
    args = ap.parse_args()

    for lv in LIGHT_LEVELS:
        if not 0 <= lv <= DMX_MAX:
            sys.exit(f"Light level {lv} outside 0..{DMX_MAX}")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Warn if this pose already has files, and ask before overwriting them
    prefix = f"{args.pose}_"
    existing = sorted(f for f in os.listdir(OUTPUT_DIR) if f.startswith(prefix))
    if existing:
        print(f"WARNING: {len(existing)} file(s) for pose {args.pose} already exist in {OUTPUT_DIR}/:")
        for f in existing[:10]:
            print(f"    {f}")
        if len(existing) > 10:
            print(f"    ... and {len(existing) - 10} more")
        answer = input("Overwrite them? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            sys.exit("Aborted, nothing captured.")
        for f in existing:
            os.remove(os.path.join(OUTPUT_DIR, f))
        print(f"Deleted {len(existing)} old file(s) for pose {args.pose}.")

    log =EventLog(os.path.join(OUTPUT_DIR, "capture_log.csv"))

    dmx = FakeDMX() if args.dry_run else EnttecDMXPro(DMX_PORT)
    cam = FakeCamera() if args.dry_run else GPhotoCamera()
    if IMAGE_QUALITY is not None:
        cam.set_image_quality(IMAGE_QUALITY)

    n_shots = len(LIGHT_LEVELS) * len(CAMERA_SETTINGS)
    est = len(LIGHT_LEVELS) * (2 * X_WAIT_AT_MAX + Y_WAIT) + n_shots * Y_WAIT
    print(f"Pose {args.pose}: {n_shots} photos, ~{est:.0f}s of waits plus exposure/download time")

    try:
        run_sweep(args.pose, prefix, dmx, cam, log, args.dry_run)
    except KeyboardInterrupt:
        print("\nInterrupted.")
    finally:
        log.close()
        cam.close()
        dmx.close()


if __name__ == "__main__":
    main()
