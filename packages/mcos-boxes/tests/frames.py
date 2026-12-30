#!/usr/bin/python3
"""How many full frames per second get from a box to the desktop, whatever the desktop could show.

    frames.py desktop SOCKET          a stand-in desktop that takes every frame at once
    frames.py hub PORT MEMORY         gives a box's programs on another port than usual to the window filter
    frames.py window WIDTH HEIGHT S   a window where every pixel changes in every frame, for S seconds
"""
import mmap
import os
import select
import socket
import struct
import subprocess
import sys
import time

for where in ("/usr/lib/mcos-boxes", "/usr/lib/mcos-box", os.environ.get("MCOS_LIB", "")):
    sys.path.insert(0, where)
from protocol import INTERFACES  # noqa: E402
from wire import Side, pack, unpack  # noqa: E402

REQUESTS = {i: {m[0]: n for n, m in enumerate(v[1])} for i, v in INTERFACES.items()}
EVENTS = {i: {m[0]: n for n, m in enumerate(v[2])} for i, v in INTERFACES.items()}

GLOBALS = [("wl_compositor", 6), ("wl_shm", 1), ("xdg_wm_base", 5), ("zxdg_decoration_manager_v1", 1)]


def desktop(path):
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path)
    listener.listen(8)
    while True:
        conn, _ = listener.accept()
        if os.fork() == 0:
            serve(conn)
            os._exit(0)
        conn.close()


def hub(port, memory):
    ours, its = socket.socketpair()
    subprocess.Popen([sys.executable, "/usr/lib/mcos-boxes/wlfilter.py", memory, "test", "Test"], stdin=its)
    its.close()
    listener = socket.socket(socket.AF_VSOCK)
    listener.bind((socket.VMADDR_CID_ANY, port))
    listener.listen(8)
    while True:
        conn, _ = listener.accept()
        socket.send_fds(ours, [b"+"], [conn.fileno()])
        conn.close()


def serve(conn):
    side, objects, serial = Side(conn), {1: "wl_display"}, 1
    pending = {}  # surface: [buffer, frame callbacks]

    def event(obj, name, *args):
        op = EVENTS[objects[obj]][name]
        body, fds = pack(INTERFACES[objects[obj]][2][op][1], args)
        side.send(obj, op, body, fds)

    def gone(obj):
        event(1, "delete_id", obj)
        del objects[obj]

    while True:
        side.flush()
        select.select([conn], [conn] if side.out else [], [])
        if not side.read():
            return
        for obj, op, body in side.messages():
            iface = objects[obj]
            name, kinds, makes, ends = INTERFACES[iface][1][op]
            if (iface, name) == ("wl_registry", "bind"):
                _, what, _, new = unpack("usun", body, side.fds)
                objects[new] = what
                if what == "wl_shm":
                    event(new, "format", 1)
                continue
            args = unpack(kinds, body, side.fds)
            for k, a in zip(kinds, args):
                if k == "h":
                    os.close(a)
                if k == "n":
                    objects[a] = makes
            if name == "sync":
                event(args[0], "done", 0)
                gone(args[0])
            elif name == "get_registry":
                for n, (what, version) in enumerate(GLOBALS, 1):
                    event(args[0], "global", n, what, version)
            elif name == "get_toplevel":
                event(args[0], "configure", 0, 0, b"")
                event(obj, "configure", serial)
            elif iface == "wl_surface":
                buffer, frames = pending.setdefault(obj, [None, []])
                if name == "attach":
                    pending[obj][0] = args[0]
                elif name == "frame":
                    frames.append(args[0])
                elif name == "commit":
                    if buffer:
                        event(buffer, "release")
                    for f in frames:
                        event(f, "done", int(time.monotonic() * 1000) & 0xFFFFFFFF)
                        gone(f)
                    pending[obj] = [None, []]
            if ends:
                gone(obj)


def window(width, height, seconds):
    s = socket.socket(socket.AF_UNIX)
    s.connect(os.path.join(os.environ["XDG_RUNTIME_DIR"], os.environ["WAYLAND_DISPLAY"]))
    side, objects, last = Side(s), {1: "wl_display"}, 1

    def ask(obj, name, *args):
        nonlocal last
        op = REQUESTS[objects[obj]][name]
        _, kinds, makes, _ = INTERFACES[objects[obj]][1][op]
        args, new = list(args), None
        if "n" in kinds:
            new = min(set(range(2, last + 2)) - objects.keys())
            last = max(last, new)
            objects[new] = makes
            args.insert(kinds.index("n"), new)
        body, fds = pack(kinds, args)
        side.send(obj, op, body, fds)
        return new

    def bind(number, iface, version):
        nonlocal last
        last += 1
        objects[last] = iface
        side.send(registry, 0, struct.pack("=I", number) + pack("sun", (iface, version, last))[0])
        return last

    def events():
        side.flush()
        select.select([s], [s] if side.out else [], [])
        if not side.read():
            sys.exit("the desktop closed the window")
        for obj, op, body in side.messages():
            name, kinds, _, _ = INTERFACES[objects[obj]][2][op]
            args = unpack(kinds, body, side.fds)
            if name == "delete_id":
                objects.pop(args[0], None)
            elif name == "error":
                sys.exit(f"error: {args}")
            yield obj, name, args

    registry, found = ask(1, "get_registry"), {}
    while not {"wl_compositor", "wl_shm", "xdg_wm_base"} <= found.keys():
        for _, name, args in events():
            if name == "global":
                found[args[1]] = args[0]
    compositor, shm, base = (bind(found[i], i, 1) for i in ("wl_compositor", "wl_shm", "xdg_wm_base"))
    surface = ask(compositor, "create_surface")
    xdg = ask(base, "get_xdg_surface", surface)
    top = ask(xdg, "get_toplevel")
    ask(top, "set_title", "Frames")
    ask(surface, "commit")
    size, buffers = width * height * 4, []
    fd = os.memfd_create("frames")
    os.ftruncate(fd, size * 3)
    memory = mmap.mmap(fd, size * 3)
    pictures = []
    for n in range(4):  # like a video: neither one colour, nor noise
        row = b"".join(bytes(((x >> 2) + n * 85 & 255, (x >> 3) * 3 + n * 40 & 255, (x * 7 >> 4) + n * 99 & 255, 255))
                       for x in range(width + height))
        pictures.append(memoryview(b"".join(row[y * 4:(y + width) * 4] for y in range(height))))
    pool = ask(shm, "create_pool", os.dup(fd), size * 3)
    for n in range(3):
        buffers.append(ask(pool, "create_buffer", n * size, width, height, width * 4, 1))
    free, count, start, waiting, drawn = list(buffers), 0, None, None, 0
    shown = False
    while start is None or time.monotonic() - start < seconds:
        if shown and waiting is None and free:
            buffer = free.pop(0)
            at = buffers.index(buffer) * size
            memory[at:at + size] = pictures[drawn % 4]  # 3 buffers, 4 pictures: always something new
            drawn += 1
            ask(surface, "attach", buffer, 0, 0)
            ask(surface, "damage", 0, 0, width, height)
            waiting = ask(surface, "frame")
            ask(surface, "commit")
        for obj, name, args in events():
            if name == "configure" and objects.get(obj) == "xdg_surface":
                ask(xdg, "ack_configure", args[0])
                shown = True
            elif name == "ping":
                ask(obj, "pong", args[0])
            elif name == "release":
                free.append(obj)
            elif name == "done" and obj == waiting:
                waiting, count = None, count + 1
                if count == 5:  # the first ones are slower
                    start, count = time.monotonic(), 6
    print(f"{width}x{height}: {(count - 6) / (time.monotonic() - start):.0f} frames per second")


if __name__ == "__main__":
    if sys.argv[1] == "desktop":
        desktop(sys.argv[2])
    elif sys.argv[1] == "hub":
        hub(int(sys.argv[2]), sys.argv[3])
    else:
        window(int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]))
