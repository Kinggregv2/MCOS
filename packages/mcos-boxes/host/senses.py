# SPDX-License-Identifier: GPL-3.0-or-later
"""What the boxes may hear and see. Every running box keeps a line open for its microphone and one for its
camera; nothing is ever sent on them unless the "Box sound and cameras" program (audio-nodes/) has a wire to that
box. That program connects to a socket only this user can reach, says what it wants in one JSON line, and then:

    {"do": "boxes"}                 gets a JSON line with the boxes
    {"do": "mic", "box": ID}        sends sound: 16 bit, stereo, 48000 per second
    {"do": "camera", "box": ID}     sends pictures: 1280x720 YUV 4:2:0, one after another
    {"do": "sound", "box": ID}      gets what the box plays, which then isn't played on the speakers
"""
import json
import os
import socket
import threading

BLOCK = {"mic": 1920, "camera": 1280 * 720 * 3 // 2}
WORDS = {"mic": "hear you", "camera": "see you"}


class Senses:
    def __init__(self, boxes, changed):
        self.boxes, self.changed = boxes, changed  # boxes(): the list for the program
        self.lines = {}   # (kind, box): the box's end
        self.live = {}    # (kind, box): who sends now
        self.takers = {}  # box: who gets its sound
        self.lock = threading.Lock()
        path = os.path.join(os.environ["XDG_RUNTIME_DIR"], "mcos-boxes.sock")
        if os.path.exists(path):
            os.unlink(path)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        os.chmod(path, 0o600)
        self.server.listen(64)
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            conn, _ = self.server.accept()
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    # --- from the boxes
    def line(self, kind, box, conn):
        """A box opened its microphone or camera line. It has nothing to say on it."""
        conn.settimeout(3)  # a box that doesn't listen must not slow anything down
        with self.lock:
            old, self.lines[kind, box] = self.lines.get((kind, box)), conn
        if old:
            old.close()

    def taker(self, box):
        return self.takers.get(box)

    def give_sound(self, box, data):
        """False when the program doesn't want this box's sound (any more)."""
        conn = self.takers.get(box)
        if conn is None:
            return False
        try:
            conn.sendall(data)
            return True
        except OSError:
            with self.lock:
                if self.takers.get(box) is conn:
                    del self.takers[box]
            return False

    # --- from the program
    def serve(self, conn):
        with conn, conn.makefile("rb") as f:
            try:
                ask = json.loads(f.readline(4096))
                what, box = ask["do"], ask.get("box")
                if what == "boxes":
                    conn.sendall(json.dumps(self.boxes()).encode() + b"\n")
                elif what == "sound":
                    conn.settimeout(1)
                    with self.lock:
                        self.takers[box] = conn
                    conn.settimeout(None)
                    f.read(1)  # until the program is gone
                    with self.lock:
                        if self.takers.get(box) is conn:
                            del self.takers[box]
                elif what in BLOCK:
                    self.pass_on(what, box, conn, f)
            except (OSError, ValueError, KeyError, TypeError):
                pass

    def pass_on(self, kind, box, conn, f):
        key, size = (kind, box), BLOCK[kind]
        with self.lock:
            self.live[key] = conn
        self.changed()
        try:
            while len(data := f.read(size)) == size:
                with self.lock:
                    if self.live.get(key) is not conn:
                        return
                    line = self.lines.get(key)
                if line is None:
                    continue
                try:
                    line.sendall(data)
                except OSError:  # the box was turned off
                    with self.lock:
                        if self.lines.get(key) is line:
                            del self.lines[key]
                    line.close()
        finally:
            with self.lock:
                if self.live.get(key) is conn:
                    del self.live[key]
            self.changed()

    def who(self):
        """{box: "hear you and see you"} for the boxes that something goes to now."""
        out = {}
        with self.lock:
            for kind in WORDS:
                for k, box in self.live:
                    if k == kind and (kind, box) in self.lines:
                        out.setdefault(box, []).append(WORDS[kind])
        return {box: " and ".join(words) for box, words in out.items()}
