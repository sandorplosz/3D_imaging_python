#!/usr/bin/env python3
"""
Light-level sweep capture for the Nikon Z9 with DMX-dimmed lighting.

For each light level L in LIGHT_LEVELS:
    1. set light to MAX, wait X seconds        (resets the lamps/eyes to a known state)
       set light to 0,   wait X seconds
    2. set light to L,   wait Y seconds        (let the drivers settle)
    3. for each camera setting:
           for each aperture: apply setting, then SHOTS_PER_SETTING times: take photo, download it, wait Y seconds

Every event (DMX change, capture start/end) is logged with a timestamp to a CSV,
so you can pick out matching frames from the Canon MS-500 video afterwards.

Hardware: Enttec DMX USB Pro (serial protocol, via pyserial) + Nikon Z9 over USB (gphoto2).

Install:
    pip install pyserial gphoto2          # gphoto2 = python bindings, needs libgphoto2

Usage:
    python capture_light_sweep.py --pose 017          # real run, file names start with "017_"
    python capture_light_sweep.py --pose 017 --dry-run   # no hardware, just prints the sequence
    python capture_light_sweep.py --pose 017 --no-camera # real DMX and timing, no camera/photos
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
LIGHT_LEVELS = [  255,   204,   191,   178,   166,   153,   140,     94,     76,     51,     26]

# ISO per aperture per light level. Each list has the same order and length as LIGHT_LEVELS.
# The apertures shot are the keys of this dict, in this order. Aperture strings must match
# what `gphoto2 --get-config f-number` lists, e.g. "f/2.5" or "f/2.8".
# Focus is not touched by the script: focus once, then put the camera in MF so it
# stays at the same distance for every aperture.
# f/2.5 values estimated as ISO ~ 39000 / (lux at object), from the previous experiment,
# capped at 51200 (highest ISO gphoto2 offers for the Z9). The 255 level was not measured;
# ~4.9 lux at the object is extrapolated from the 255/204 ratio of the previous setup.
ISO = {
    "f/2.5": [8000, 20000, 25600, 32000, 51200, 51200, 51200, 51200, 51200, 51200, 51200],
    "f/7.1": [51200, 51200, 51200, 51200, 51200, 51200, 51200, 51200, 51200, 51200, 51200],
}

DMX_16BIT = False                 # True if your drivers use 16-bit (coarse+fine) channels
DMX_MAX = 65535 if DMX_16BIT else 255

X_WAIT_AT_MAX = 0.5               # 'X': seconds to hold at max before each level
Y_WAIT = 0.5                      # 'Y': seconds to settle after setting L, and after each photo

# DMX start channels (1-based) of the lamps that should all follow the same level.
# In 16-bit mode each lamp uses channel N (coarse) and N+1 (fine).
DMX_CHANNELS = [1]

DMX_PORT = "/dev/ttyUSB0"         # Enttec DMX USB Pro serial device

# Shutter speed for the main photo at every light level (ISO comes from the ISO dict).
# Values must match what `gphoto2 --get-config shutterspeed` / `--get-config iso` list as choices.
SHUTTER = "1/30"

# Pause after all photos at the first light level and wait for Enter before continuing.
# The lights stay at the first level during the pause.
PAUSE_AFTER_FIRST_LEVEL = True

# Number of photos to take for each setting at each light level (including the
# first-level extra shot). With more than 1, file names get a _s01, _s02, ... suffix.
SHOTS_PER_SETTING = 4

# Extra photo(s) taken only at the FIRST light level, after the main photos, set per aperture.
# Each aperture has a list of {shutterspeed, iso} settings; an empty list (or leaving the
# aperture out) means no extra photo at that aperture.
FIRST_LEVEL_EXTRA_SETTINGS = {
    "f/2.5": [{"shutterspeed": "1/4", "iso": "100"}],
    "f/7.1": [{"shutterspeed": "1.6", "iso": "100"}],
}

# Image quality to set on the camera at start-up (gphoto2 config "imagequality").
# For both files use the RAW+JPEG choice, e.g. "NEF+Fine"; check the exact string with
# `gphoto2 --get-config imagequality`. None = keep whatever is set on the camera.
IMAGE_QUALITY = "NEF+Fine"

# If the camera drops off USB, reconnect and retry the failed step this many times in total,
# waiting up to RECONNECT_TIMEOUT seconds for it to come back each time.
CAMERA_RETRIES = 3
RECONNECT_TIMEOUT = 30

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
    """Nikon over gphoto2. If the USB connection drops, it reconnects and retries the
    failed step (up to CAMERA_RETRIES times) instead of ending the run."""

    def __init__(self):
        import gphoto2 as gp
        self.gp = gp
        self.image_quality = None
        self.last_setting = None
        self.cam = gp.Camera()
        self.cam.init()

    # --- connection handling ---------------------------------------------------

    def _reconnect(self):
        gp = self.gp
        try:
            self.cam.exit()
        except gp.GPhoto2Error:
            pass
        deadline = time.time() + RECONNECT_TIMEOUT
        while True:
            time.sleep(2)
            try:
                self.cam = gp.Camera()
                self.cam.init()
                break
            except gp.GPhoto2Error as e:
                if time.time() > deadline:
                    raise RuntimeError(f"Camera did not come back within {RECONNECT_TIMEOUT}s ({e})")
        print("    [CAM] reconnected")
        if self.image_quality is not None:
            self._apply(self.image_quality)
        if self.last_setting is not None:
            self._apply(self.last_setting)      # make sure the retried shot uses the right settings

    def _retry(self, what, fn, *args):
        gp = self.gp
        for attempt in range(1, CAMERA_RETRIES + 1):
            try:
                if attempt > 1:
                    self._reconnect()
                return fn(*args)
            except gp.GPhoto2Error as e:
                if attempt == CAMERA_RETRIES:
                    raise
                print(f"    [CAM] {what} failed ({e}); reconnecting, attempt {attempt + 1}/{CAMERA_RETRIES}")

    # --- settings ----------------------------------------------------------------

    def _apply(self, setting: dict):
        cfg = self.cam.get_config()
        for name, value in setting.items():
            node = cfg.get_child_by_name(name)
            node.set_value(value)
        self.cam.set_config(cfg)

    def apply(self, setting: dict):
        self.last_setting = setting
        self._retry("apply settings", self._apply, setting)

    def set_image_quality(self, quality):
        self.image_quality = {"imagequality": quality}
        self.apply(self.image_quality)

    # --- capture -----------------------------------------------------------------

    def _download(self, folder, name, path_stem):
        gp = self.gp
        path = path_stem + os.path.splitext(name)[1].lower()
        self.cam.file_get(folder, name, gp.GP_FILE_TYPE_NORMAL).save(path)
        try:
            self.cam.file_delete(folder, name)
        except gp.GPhoto2Error:
            pass                               # fine if it only lived in camera RAM
        return path

    def _capture(self, path_stem):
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

    def capture(self, path_stem):
        """Capture and download every file the shot produces (one, or two for RAW+JPEG)
        to path_stem + extension, deleting them from the camera. Returns the list of paths."""
        return self._retry("capture", self._capture, path_stem)

    def close(self):
        try:
            self.cam.exit()
        except self.gp.GPhoto2Error:
            pass                               # camera already gone; nothing to close


class NoCamera:
    """Used with --no-camera: runs the full timing of the sweep but takes no photos."""
    def set_image_quality(self, quality):
        pass

    def apply(self, setting):
        pass

    def capture(self, path_stem):
        print(f"    [no camera] skip photo {os.path.basename(path_stem)}")
        return []

    def close(self):
        pass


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
    tag = f"{ss}s_ISO{iso}"
    if "f-number" in setting:
        tag += "_F" + setting["f-number"].replace("f/", "")
    return tag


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

def settings_for(i):
    """Camera settings to shoot at the i-th light level, each one at every aperture."""
    settings = [{"shutterspeed": SHUTTER, "iso": str(isos[i]), "f-number": ap}
                for ap, isos in ISO.items()]
    if i == 0:
        settings += [{**s, "f-number": ap}
                     for ap, extras in FIRST_LEVEL_EXTRA_SETTINGS.items() for s in extras]
    return settings


def run_sweep(pose, prefix, dmx, cam, log, dry_run):
    for i, level in enumerate(LIGHT_LEVELS):
        isos = ", ".join(f"{ap}: ISO {v[i]}" for ap, v in ISO.items())
        print(f"\n=== Light level {level} ({isos}) ===")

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
        for setting in settings_for(i):
            tag = setting_tag(setting)
            cam.apply(setting)
            for shot in range(1, SHOTS_PER_SETTING + 1):
                suffix = f"_s{shot:02d}" if SHOTS_PER_SETTING > 1 else ""
                stem = os.path.join(OUTPUT_DIR, f"{prefix}L{level:05d}_{tag}{suffix}")
                if isinstance(cam, NoCamera):
                    cam.capture(stem)
                    log.log(pose, "capture_skipped", level, tag + suffix)
                else:
                    log.log(pose, "capture_start", level, tag + suffix)
                    paths = cam.capture(stem)
                    log.log(pose, "capture_end", level, tag + suffix, ";".join(paths))
                    print(f"    saved {', '.join(paths)}")
                wait(Y_WAIT, dry_run)

        if i == 0 and PAUSE_AFTER_FIRST_LEVEL and len(LIGHT_LEVELS) > 1:
            log.log(pose, "pause", level)
            input("\n>>> First level done. Press Enter to continue with the rest... ")
            log.log(pose, "resume", level)

    if FINAL_LEVEL is not None:
        dmx.set_level(DMX_CHANNELS, FINAL_LEVEL, DMX_16BIT)
        log.log(pose, "dmx_final", FINAL_LEVEL)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pose", required=True, help="pose label used in file names, e.g. 017 or rot12_elev2")
    ap.add_argument("--dry-run", action="store_true", help="no hardware; print the sequence instead")
    ap.add_argument("--no-camera", action="store_true",
                    help="run the DMX light sequence with real timing, but don't connect to the camera or take photos")
    args = ap.parse_args()

    for ap, isos in ISO.items():
        if len(isos) != len(LIGHT_LEVELS):
            sys.exit(f"ISO['{ap}'] has {len(isos)} values but LIGHT_LEVELS has {len(LIGHT_LEVELS)}")
    for lv in LIGHT_LEVELS:
        if not 0 <= lv <= DMX_MAX:
            sys.exit(f"Light level {lv} outside 0..{DMX_MAX}")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Warn if this pose already has files, and ask before overwriting them
    prefix = f"{args.pose}_"
    existing = sorted(f for f in os.listdir(OUTPUT_DIR) if f.startswith(prefix))
    if existing and not args.no_camera:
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

    log = EventLog(os.path.join(OUTPUT_DIR, "capture_log.csv"))

    dmx = FakeDMX() if args.dry_run else EnttecDMXPro(DMX_PORT)
    if args.no_camera:
        cam = NoCamera()
    elif args.dry_run:
        cam = FakeCamera()
    else:
        cam = GPhotoCamera()
    if IMAGE_QUALITY is not None:
        cam.set_image_quality(IMAGE_QUALITY)

    if SHOTS_PER_SETTING < 1:
        sys.exit("SHOTS_PER_SETTING must be at least 1")
    n_shots = SHOTS_PER_SETTING * sum(len(settings_for(i)) for i in range(len(LIGHT_LEVELS)))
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