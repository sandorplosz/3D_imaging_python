import serial, time

PORT = "/dev/ttyUSB0"            # Windows; Linux: "/dev/ttyUSB0"; macOS: "/dev/tty.usbserial-XXXX"

def send_dmx(ser, channels):
    """channels: dict {channel_number (1-512): value (0-255)}"""
    data = bytearray(513)            # index 0 = start code 0x00
    for ch, val in channels.items():
        data[ch] = val
    n = len(data)
    packet = bytes([0x7E, 6, n & 0xFF, n >> 8]) + data + bytes([0xE7])
    ser.write(packet)

with serial.Serial(PORT, baudrate=57600, timeout=1) as ser:
    i=255
    while i>=0:
        send_dmx(ser, {1: i})          # channel 1 full
        time.sleep(0.01)
        i=i-1
