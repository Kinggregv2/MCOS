# SPDX-License-Identifier: GPL-3.0-or-later
"""Wayland messages: taking them apart, putting them together, and carrying them between a box and
the main system. Used by wlfilter.py on the main system and screen.py in the box."""
import collections
import os
import select
import socket
import stat
import struct

MAX_FDS = 28
MAX_WAITING = 64 << 20   # bytes a side may leave unread before it's cut off
SERVER_IDS = 0xFF000000
SHARED = -2              # in place of a file: "the memory this box shares with the main system"
SHARED_SIZE = 2 << 30    # only what's used takes memory
POOL_SIZE = SHARED_SIZE - 4096  # Wayland's sizes are signed 32 bit numbers


class Refused(Exception):
    """The box broke the rules: its connection ends."""


class Side:
    """A Wayland connection on this computer: messages in, messages out, with their file descriptors."""
    def __init__(self, sock):
        self.sock = sock
        sock.setblocking(False)
        self.data, self.fds = bytearray(), collections.deque()
        self.out = collections.deque()  # (bytes, fds)
        self.waiting = 0

    def read(self):
        try:
            data, anc, flags, _ = self.sock.recvmsg(65536, socket.CMSG_SPACE(4 * 253))
        except BlockingIOError:
            return True
        for level, kind, raw in anc:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                self.fds.extend(struct.unpack(f"{len(raw) // 4}i", raw[:len(raw) // 4 * 4]))
        if len(self.fds) > 1024 or flags & socket.MSG_CTRUNC:
            raise Refused("too many files")
        self.data += data
        return bool(data)

    def messages(self):
        at = 0
        while len(self.data) - at >= 8:
            obj, word = struct.unpack_from("=II", self.data, at)
            size = word >> 16
            if size < 8 or size % 4:
                raise Refused("bad message size")
            if len(self.data) - at < size:
                break
            body = bytes(self.data[at + 8:at + size])
            at += size
            yield obj, word & 0xFFFF, body
        del self.data[:at]

    def message(self, obj, opcode, body):
        size = len(body) + 8
        if size > 0xFFFF:
            raise Refused("message too long")
        return struct.pack("=II", obj, size << 16 | opcode) + body

    def queue(self, data, fds=()):
        self.out.append((data, list(fds)))
        self.waiting += len(data)
        if self.waiting > MAX_WAITING:
            raise Refused("doesn't read its messages")

    def send(self, obj, opcode, body, fds=()):
        self.queue(self.message(obj, opcode, body), fds)

    def flush(self):
        while self.out:
            chunk, fds, taken = [], [], 0
            size = 0
            for data, f in self.out:
                if chunk and (size + len(data) > 65536 or len(fds) + len(f) > MAX_FDS):
                    break
                chunk.append(data)
                size += len(data)
                fds += f
                taken += 1
            chunk = b"".join(chunk)
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack(f"{len(fds)}i", *fds))] if fds else []
            try:
                sent = self.sock.sendmsg([chunk], anc)
            except BlockingIOError:
                return
            for f in fds:
                os.close(f)
            for _ in range(taken):
                self.out.popleft()
            if sent < size:
                self.out.appendleft((chunk[sent:], []))
            self.waiting -= sent

    # what a loop has to wait for, and what it does then
    def watch(self, poll):
        poll.register(self.sock, select.POLLIN | (select.POLLOUT if self.out else 0))

    def ready(self, events):
        """False when the other end is gone."""
        return self.read() if events.get(self.sock.fileno(), 0) & ~select.POLLOUT else True


HEAD = struct.Struct("=BII")  # what follows, how long it is, number of the pipe
MESSAGES, MEMORY, FILE, PIPE, DATA, END, KILL = range(7)
MAX_FILE = 4 << 20       # a keyboard layout
MAX_PIPES = 64


class Wire(Side):
    """The same between a box and the main system, where files can't be passed on: pipes (copy and
    paste) and small files (the keyboard layout) are carried along, and pictures are in shared memory."""
    def __init__(self, sock):
        super().__init__(sock)
        self.raw, self.number = bytearray(), 0
        self.readers = {}  # number: end of a pipe that somebody here writes to
        self.writers = {}  # number: [fd, waiting data, how much, whether it's over]
        self.kill = None   # what to do when the other side wants the program to end at once

    def frame(self, what, data=b"", number=0):
        self.queue(HEAD.pack(what, len(data), number) + data)

    def send(self, obj, opcode, body, fds=()):
        for fd in fds:
            if fd == SHARED:
                self.frame(MEMORY)
            elif stat.S_ISREG(os.fstat(fd).st_mode):
                self.frame(FILE, os.pread(fd, MAX_FILE, 0))
                os.close(fd)
            else:
                self.number += 1
                os.set_blocking(fd, False)
                self.writers[self.number] = [fd, collections.deque(), 0, False]
                self.frame(PIPE, number=self.number)
        self.frame(MESSAGES, self.message(obj, opcode, body))

    def read(self):
        try:
            data = self.sock.recv(262144)
        except BlockingIOError:
            return True
        self.raw += data
        at = 0
        while len(self.raw) - at >= HEAD.size:
            what, size, number = HEAD.unpack_from(self.raw, at)
            if size > MAX_FILE or what > KILL:
                raise Refused("bad data")
            if len(self.raw) - at - HEAD.size < size:
                break
            at += HEAD.size
            self.take(what, self.raw[at:at + size], number)
            at += size
        del self.raw[:at]
        return bool(data)

    def take(self, what, data, number):
        if what == MESSAGES:
            self.data += data
            return
        if what == KILL:
            if self.kill is None:
                raise Refused("bad data")
            self.kill()
            return
        if len(self.fds) > 256 or len(self.readers) > MAX_PIPES:
            raise Refused("too many files")
        if what == MEMORY:
            self.fds.append(SHARED)
        elif what == FILE:
            fd = os.memfd_create("mcos", os.MFD_CLOEXEC)
            os.write(fd, data)
            self.fds.append(fd)
        elif what == PIPE:
            if number in self.readers:
                raise Refused("bad pipe")
            self.readers[number], w = os.pipe()
            self.fds.append(w)
        elif w := self.writers.get(number):
            if what == END:
                w[3] = True
            else:
                w[1].append(data)
                w[2] += len(data)
            if w[2] > MAX_WAITING or w[3] and not w[1]:
                self.close_writer(number)

    def close_writer(self, number):
        os.close(self.writers.pop(number)[0])

    def close_reader(self, number):
        os.close(self.readers.pop(number))
        self.frame(END, number=number)

    def watch(self, poll):
        super().watch(poll)
        for fd in self.readers.values() if self.waiting < 1 << 20 else ():
            poll.register(fd, select.POLLIN)
        for w in self.writers.values():
            if w[1]:
                poll.register(w[0], select.POLLOUT)

    def ready(self, events):
        for number, fd in list(self.readers.items()):
            if events.get(fd):
                data = os.read(fd, 65536)
                if data:
                    self.frame(DATA, data, number)
                else:
                    self.close_reader(number)
        for number, w in list(self.writers.items()):
            if events.get(w[0]):
                try:
                    while w[1]:
                        n = os.write(w[0], w[1][0])
                        w[2] -= n
                        if n < len(w[1][0]):
                            w[1][0] = w[1][0][n:]
                            break
                        w[1].popleft()
                except BlockingIOError:
                    pass
                except OSError:
                    self.close_writer(number)
                    continue
                if w[3] and not w[1]:
                    self.close_writer(number)
        return super().ready(events)


def unpack(kinds, body, fds):
    args, at = [], 0
    try:
        for k in kinds:
            if k == "h":
                args.append(fds.popleft())
                continue
            v = struct.unpack_from("=i" if k in "if" else "=I", body, at)[0]
            at += 4
            if k in "sa":
                if v > len(body) - at:
                    raise Refused("bad length")
                raw = body[at:at + v]
                at += (v + 3) & ~3
                if k == "s":
                    v = None if v == 0 else raw[:-1].decode("utf-8", "replace")
                else:
                    v = raw
            args.append(v)
    except (struct.error, IndexError):
        raise Refused("message cut short") from None
    if at != len(body):
        raise Refused("message with extra data")
    return args


def pack(kinds, args):
    out, fds = [], []
    for k, v in zip(kinds, args):
        if k == "h":
            fds.append(v)
        elif k in "sa":
            raw = b"" if v is None else v.encode() + b"\0" if k == "s" else v
            out.append(struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4))
        else:
            out.append(struct.pack("=i" if k in "if" else "=I", v))
    return b"".join(out), fds
