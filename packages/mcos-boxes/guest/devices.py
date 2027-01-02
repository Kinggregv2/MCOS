#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The box's microphone and camera (runs as the box's user). Both are always there, so programs find them.
What comes out of them is what the main system sends: silence and a black picture until it does."""
import array
import fcntl
import os
import select
import socket
import struct
import sys
import threading
import time

MICROPHONE_PORT, CAMERA_PORT = 6003, 6004
PIPE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"), "mcos-microphone")
CAMERA = "/dev/video0"
WIDTH, HEIGHT = 1280, 720
FRAME = WIDTH * HEIGHT * 3 // 2  # YUV, 4:2:0
BLACK = b"\x10" * (WIDTH * HEIGHT) + b"\x80" * (WIDTH * HEIGHT // 2)
BLOCK = 480 * 4  # 10 ms: 16 bit, stereo, 48000 per second


def host(port):
    while True:
        s = socket.socket(socket.AF_VSOCK)
        try:
            s.connect((2, port))
            return s
        except OSError:
            s.close()
            time.sleep(3)  # nobody is logged in on the main system yet


def microphone():
    while not os.path.exists(PIPE):
        time.sleep(0.5)
    pipe = os.open(PIPE, os.O_WRONLY)
    fcntl.fcntl(pipe, fcntl.F_SETPIPE_SZ, 16384)  # no more than this can be late
    os.set_blocking(pipe, False)
    while True:
        with host(MICROPHONE_PORT) as s, s.makefile("rb") as f:
            try:
                while len(block := f.read(BLOCK)) == BLOCK:
                    samples = array.array("I", block)
                    faster = array.array("I", bytes(4 * len(block)))  # see pipewire.conf.d/mcos.conf
                    for n in range(4):
                        faster[n::4] = samples
                    try:
                        os.write(pipe, faster.tobytes())
                    except BlockingIOError:
                        pass  # nothing is listening
            except OSError:
                pass
        time.sleep(1)


def open_camera():
    """v4l2loopback: what's written to it is what programs see."""
    fd = os.open(CAMERA, os.O_RDWR)
    form = struct.pack("=I4x12I152x", 2, WIDTH, HEIGHT, 0x32315559, 1, WIDTH, FRAME, 1, 0, 0, 0, 0, 0)  # YU12
    fcntl.ioctl(fd, 0xC0D05605, form)  # VIDIOC_S_FMT, output
    return fd


def camera():
    while True:
        try:
            fd = open_camera()
            break
        except OSError as e:
            print("camera:", e, file=sys.stderr)
            time.sleep(5)
    os.write(fd, BLACK)
    latest = [BLACK, time.monotonic()]

    def still():
        """Programs expect pictures all the time, also when nothing comes."""
        while True:
            time.sleep(0.1)
            if time.monotonic() - latest[1] > 0.5:
                os.write(fd, BLACK)
    threading.Thread(target=still, daemon=True).start()
    while True:
        with host(CAMERA_PORT) as s:
            frame, view, have = bytearray(FRAME), None, 0
            view = memoryview(frame)
            try:
                while n := s.recv_into(view[have:]):
                    have += n
                    if have == FRAME:
                        have = 0
                        if not select.select([s], [], [], 0)[0] or time.monotonic() - latest[1] > 0.1:  # skip what's late
                            latest[1] = time.monotonic()
                            os.write(fd, frame)
            except OSError:
                pass
        time.sleep(1)


if __name__ == "__main__":
    threading.Thread(target=microphone, daemon=True).start()
    camera()
