#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop's side of MC-OS Boxes (runs as the user): shows the boxes' windows, puts their
programs in the menu, plays their sound, and passes files on when the user agrees."""
import base64
import configparser
import html
import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import QObject, QStandardPaths, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QImage
from PyQt6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox, QSystemTrayIcon

import receive
import senses
import vpnfile
from common import (
    APP_ID, CAMERA_PORT, COLOURS, EVENTS_PORT, INTERNET, LIB, MICROPHONE_PORT, SCREENS, SOCKET, SOUND_PORT, WINDOWS_PORT,
    ask, clean, colour_scheme,
)

HOME = os.path.expanduser("~")
CONFIG = os.environ.get("XDG_CONFIG_HOME", f"{HOME}/.config")
SHARE = os.environ.get("XDG_DATA_HOME", f"{HOME}/.local/share")
HERE, WALLPAPER, VPN = "The main system", "The main system, as the wallpaper", "The main system, as a VPN bridge"
MENU, ICONS, SCHEMES = f"{SHARE}/applications", f"{SHARE}/icons/mcos-boxes", f"{SHARE}/color-schemes"


# --- windows
class Windows:
    """For each box: the window filter, which gets a connection for every program."""
    def __init__(self, box):
        self.box, self.shown = box, 0
        self.socket, its = socket.socketpair()
        self.filter = subprocess.Popen(
            [sys.executable, f"{LIB}/wlfilter.py", f"{SCREENS}/{box['id']}", box["id"], box["label"],
             *(["--fullscreen"] if box.get("fullscreen") else [])],
            stdin=its, stdout=subprocess.PIPE if box["throwaway"] else subprocess.DEVNULL)
        its.close()

    def alive(self):
        return self.filter.poll() is None

    def add(self, conn):
        socket.send_fds(self.socket, [b"+"], [conn.fileno()])
        conn.close()

    def close(self):
        """No new windows. The ones that are open stay until their program ends."""
        self.socket.close()


# --- the KDE menu, title bar colours
def ini(path):
    c = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=False)
    c.optionxform = str
    c.read(path, encoding="utf-8")
    return c


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".new", path)
    return True


def title_bars(boxes):
    """A KWin window rule for each box: its windows' title bars have its colour."""
    path = f"{CONFIG}/kwinrulesrc"
    c = ini(path)
    before = {s: dict(c[s]) for s in c.sections()}
    for s in c.sections():
        if s.startswith("mcos-box-"):
            c.remove_section(s)
    if not c.has_section("General"):
        c.add_section("General")
    rules = [r for r in c["General"].get("rules", "").split(",") if r and not r.startswith("mcos-box-")]
    changed = False
    for b in boxes:
        name = f"McosBox-{b['id']}"
        changed |= put(f"{SCHEMES}/{name}.colors", colour_scheme(name, COLOURS[b["colour"]]))
        c[f"mcos-box-{b['id']}"] = {
            "Description": f"MC-OS Boxes: {b['label']}", "wmclass": f"mcos.box.{b['id']}.", "wmclassmatch": "2",
            "decocolor": name, "decocolorrule": "2"}
        rules.insert(0, f"mcos-box-{b['id']}")
    c["General"]["count"], c["General"]["rules"] = str(len(rules)), ",".join(rules)
    if changed or {s: dict(c[s]) for s in c.sections()} != before:
        os.makedirs(CONFIG, exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as f:
            c.write(f, space_around_delimiters=False)
        os.replace(path + ".new", path)
        subprocess.run(["dbus-send", "--session", "--print-reply", "--dest=org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure"],
                       check=False, stdout=subprocess.DEVNULL, timeout=20)  # without the reply it may not arrive


def entry(**keys):
    return "[Desktop Entry]\nType=Application\n" + "".join(
        f"{k.replace('_', '-')}={str(v).replace(chr(92), chr(92) * 2)}\n" for k, v in keys.items())


def menu_for(box, apps):
    """Writes the box's programs into the KDE menu. Names and pictures from a box are only data."""
    prefix, keep = f"mcos.box.{box['id']}.", set()
    for app in apps if isinstance(apps, list) else []:
        app_id, name = str(app.get("id")), clean(app.get("name"), 60)
        if not APP_ID.fullmatch(app_id) or not name:
            continue
        file, icon = f"{prefix}{app_id}.desktop", "application-x-executable"
        try:
            pixels = base64.b64decode(app.get("icon") or "", validate=True)
        except (ValueError, TypeError):
            pixels = b""
        if len(pixels) == 64 * 64 * 4:
            icon = f"{ICONS}/{prefix}{app_id}.png"
            os.makedirs(ICONS, exist_ok=True)
            QImage(pixels, 64, 64, 256, QImage.Format.Format_RGBA8888).save(icon)
        put(f"{MENU}/{file}", entry(
            Name=f"{name} ({box['label']})", Icon=icon, Exec=f"mcos-boxes launch {box['id']} {app_id}",
            Categories=f"X-MCOS-Box-{box['id']};", StartupNotify="false", X_MCOS_Box=box["id"]))
        keep.add(file)
    forget(prefix, keep)


def forget(prefix, keep=()):
    for f in os.listdir(MENU) if os.path.isdir(MENU) else []:
        if f.startswith(prefix) and f not in keep:
            os.unlink(f"{MENU}/{f}")
            icon = f"{ICONS}/{f[:-8]}.png"
            if os.path.exists(icon):
                os.unlink(icon)


def menu_folders(boxes):
    folders = []
    for b in boxes:
        put(f"{SHARE}/desktop-directories/mcos-box-{b['id']}.directory",
            f"[Desktop Entry]\nType=Directory\nName={b['label']}\nIcon=folder-{b['colour']}\n")
        folders.append(f"<Menu><Name>mcos-box-{b['id']}</Name><Directory>mcos-box-{b['id']}.directory</Directory>"
                       f"<Include><Category>X-MCOS-Box-{b['id']}</Category></Include></Menu>")
    put(f"{CONFIG}/menus/applications-merged/mcos-boxes.menu",
        '<!DOCTYPE Menu PUBLIC "-//freedesktop//DTD Menu 1.0//EN" '
        '"http://www.freedesktop.org/standards/menu-spec/1.0/menu.dtd">\n'
        "<Menu><Name>Applications</Name>" + "".join(folders) + "</Menu>\n")


class Session(QObject):
    ask_file = pyqtSignal(object)
    problem = pyqtSignal(str)
    senses_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.lock = threading.RLock()
        self.boxes, self.windows, self.dirty = {}, {}, set()
        self.ask_file.connect(self.on_file)
        self.problem.connect(lambda t: self.tray.showMessage("MC-OS Boxes", html.escape(t, quote=False)))
        self.tray = QSystemTrayIcon(QIcon.fromTheme("mcos-boxes", QIcon.fromTheme("virtual-machine")))
        self.tray.setToolTip("MC-OS Boxes")
        menu = QMenu()
        menu.addAction("Open MC-OS Boxes", lambda: subprocess.Popen(["mcos-boxes"]))
        menu.addAction("Sound and cameras…", lambda: subprocess.Popen(["mcos-boxes-sound"]))
        self.menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda why: why == QSystemTrayIcon.ActivationReason.Trigger
                                    and subprocess.Popen(["mcos-boxes"]))
        self.tray.show()
        self.senses = senses.Senses(self.for_senses, self.senses_changed.emit)
        self.senses_changed.connect(self.show_senses)
        for port, target in ((WINDOWS_PORT, self.on_window), (EVENTS_PORT, self.on_event), (SOUND_PORT, self.on_sound),
                             (MICROPHONE_PORT, lambda box, conn: self.senses.line("mic", box["id"], conn)),
                             (CAMERA_PORT, lambda box, conn: self.senses.line("camera", box["id"], conn))):
            self.listen(port, target)
        threading.Thread(target=self.keep_up, daemon=True).start()

    def for_senses(self):
        with self.lock:
            return [{"id": b["id"], "label": b["label"], "colour": "#%02x%02x%02x" % COLOURS[b["colour"]], "running": b["running"],
                     "old": b.get("agent", 1) < 5} for b in self.boxes.values() if b["id"] != INTERNET and not b.get("hidden")]

    def show_senses(self):
        """The tray says which boxes hear or see the user now."""
        with self.lock:
            lines = [f"{self.boxes[box]['label']} can {what}" for box, what in self.senses.who().items() if box in self.boxes]
        self.tray.setToolTip("MC-OS Boxes" + "".join(f"\n{html.escape(text, quote=False)}" for text in lines))

    def listen(self, port, target):
        s = socket.socket(socket.AF_VSOCK)
        s.bind((0xFFFFFFFF, port))
        s.listen(64)

        def loop():
            while True:
                conn, peer = s.accept()
                try:
                    box = self.who(peer[0])
                except (OSError, RuntimeError, ValueError, KeyError) as e:
                    print("who:", e, file=sys.stderr)
                    box = None
                if box is None:
                    conn.close()
                    continue
                threading.Thread(target=target, args=(box, conn), daemon=True).start()
        threading.Thread(target=loop, daemon=True).start()

    def who(self, cid):
        """The box behind a connection. The address is given by the main system's kernel, not by the box."""
        for again in (False, True):
            if again:
                self.refresh()
            with self.lock:
                for b in self.boxes.values():
                    if b["cid"] == cid:
                        return b
        return None

    # --- keeping up with the service
    def refresh(self):
        with self.lock:  # also while asking: an older list must not replace a newer one
            boxes = ask({"do": "list"})["boxes"]
            old, self.boxes = self.boxes, {b["id"]: b for b in boxes}
            shown = [b for b in boxes if b["id"] != INTERNET]
            for box in old.keys() - self.boxes.keys():
                forget(f"mcos.box.{box}.")
                if box in self.windows:
                    self.windows.pop(box).close()
            title_bars(shown)
            menu_folders([b for b in shown if not b["throwaway"]])
        return shown

    def keep_up(self):
        known, plugged = {}, None
        while True:
            try:
                self.senses_changed.emit()
                now = {d["id"]: d for d in ask({"do": "usb"})}
                for d in now.values() if plugged is not None else ():
                    if d["id"] not in plugged and not d["box"] and d["kind"] != "input":
                        self.problem.emit(f"{d['name']} was plugged in. To use it in a box: MC-OS Boxes > USB devices.")
                plugged = now
                for b in self.refresh():
                    if b["throwaway"]:
                        continue
                    seen = (b["running"], tuple(b["apps"]))
                    if b["running"] and (known.get(b["id"]) != seen or b["id"] in self.dirty):
                        self.dirty.discard(b["id"])
                        menu_for(b, ask({"do": "apps", "box": b["id"]}))
                        known[b["id"]] = seen
            except (OSError, RuntimeError, ValueError) as e:
                print("boxes:", e, file=sys.stderr)
            time.sleep(4)

    # --- what the boxes send
    def on_window(self, box, conn):
        try:
            with self.lock:
                w = self.windows.get(box["id"])
                if w is None or not w.alive() or any(w.box.get(k) != box.get(k) for k in ("label", "fullscreen")):
                    if w:
                        w.close()
                    w = self.windows[box["id"]] = Windows(box)
                    if box["throwaway"]:
                        threading.Thread(target=self.throw_away, args=(w,), daemon=True).start()
                w.add(conn)
        except OSError as e:
            print("window:", e, file=sys.stderr)
            conn.close()

    def throw_away(self, w):
        """When a throwaway box's last window was closed, everything in it goes. Windows are counted, not
        connections: helpers without a window stay connected."""
        while seen := os.read(w.filter.stdout.fileno(), 4096):
            w.shown += seen.count(b"+") - seen.count(b"-")
            # a new window within a few seconds (a program that restarts itself) keeps the box
            if w.shown <= 0 and not select.select([w.filter.stdout], [], [], 6)[0]:
                try:
                    ask({"do": "stop", "box": w.box["id"]})
                except (OSError, RuntimeError) as e:
                    print("throwaway:", e, file=sys.stderr)

    def on_event(self, box, conn):
        with conn:
            conn.settimeout(30)
            f = conn.makefile("rb")
            try:
                e = json.loads(f.readline(65536))
                if e.get("event") == "programs":
                    self.dirty.add(box["id"])
                elif e.get("event") == "file":
                    job = {"from": box, "name": clean(os.path.basename(str(e["name"])), 200) or "file",
                           "size": max(0, int(e["size"])), "done": threading.Event(), "to": None}
                    self.ask_file.emit(job)
                    job["done"].wait()
                    conn.settimeout(None)
                    if job["to"] is None:
                        conn.sendall(b"no\n")
                        return
                    conn.sendall(b"send\n")
                    if job["to"] in (HERE, WALLPAPER, VPN):
                        self.take_in(job, f)
                    else:
                        self.pass_on(job, f)
                    conn.sendall(b"done\n")
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as err:
                print("event:", err, file=sys.stderr)

    def take_in(self, job, f):
        """A file for the main system. See receive.py for what keeps it harmless."""
        name, size, place = job["name"], job["size"], QStandardPaths.StandardLocation
        try:
            if job["to"] == VPN:
                return self.problem.emit(self.vpn_bridge(receive.read_text(f, min(size, vpnfile.LIMIT + 1)), name))
            kind = receive.kind(name, size)
            folder = QStandardPaths.writableLocation(
                place.PicturesLocation if kind == receive.PICTURE else place.DownloadLocation) or HOME
            if kind == receive.PICTURE:
                self.problem.emit(f"Making a clean copy of {name}…")
            path = {receive.PICTURE: receive.picture, receive.TEXT: receive.text,
                    receive.OTHER: receive.other}[kind](f, name, size, folder)
            if job["to"] == WALLPAPER and receive.wallpaper(path):
                return self.problem.emit(f"{os.path.basename(path)} is your wallpaper now.")
            return self.problem.emit(f"{os.path.basename(path)} is in {os.path.basename(folder)} now.")
        except (OSError, RuntimeError) as e:
            self.problem.emit(str(e) if isinstance(e, RuntimeError) else f"{name} couldn't be saved: {e.strerror}")
            raise

    def vpn_bridge(self, text, name):
        try:
            vpnfile.parse(text)
        except vpnfile.BadFile as e:
            raise RuntimeError(str(e)) from None
        taken = {b["name"].lower() for b in ask({"do": "list"})["bridges"]}
        first = name = clean(os.path.splitext(name)[0], 24) or "VPN"
        n = 2
        while name.lower() in taken | {"none"}:
            name, n = f"{first} {n}", n + 1
        ask({"do": "bridge-add", "name": name, "kind": "vpn", "vpn": text})
        return f"The bridge {name} is ready. Pick it in a box's settings, under Internet."

    def pass_on(self, job, f):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(SOCKET)
            s.sendall(json.dumps({"do": "put", "box": job["to"], "name": job["name"], "size": job["size"],
                                  "from": job["from"]["label"]}).encode() + b"\n")
            left = job["size"]
            while left:
                data = f.read(min(left, 1 << 20))
                if not data:
                    break
                s.sendall(data)
                left -= len(data)
            s.shutdown(socket.SHUT_WR)
            for line in s.makefile("r"):
                answer = json.loads(line)
                if "error" in answer:
                    self.problem.emit(answer["error"])
                    raise RuntimeError(answer["error"])
                if "ok" in answer:
                    label = self.boxes[job["to"]]["label"]
                    self.problem.emit(f"{answer['ok']} is in {label}'s Downloads folder now.")

    def on_file(self, job):
        """The question is asked here, on the main system, so no box can answer it for the user."""
        others = [b for b in self.boxes.values()
                  if b["id"] not in (INTERNET, job["from"]["id"]) and not b["throwaway"]]
        size, kind = job["size"], receive.kind(job["name"], job["size"])
        places = [b["label"] for b in others] + [HERE]
        if kind == receive.PICTURE:
            places.append(WALLPAPER)
        if job["name"].lower().endswith(".conf") and size <= vpnfile.LIMIT:
            places.append(VPN)
        name = job["name"].replace("<", "‹")  # so it's never shown as HTML
        size = f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{size / 1e3:.1f} kB"
        place, ok = QInputDialog.getItem(
            None, "Send a file", f"{job['from']['label']} wants to send \"{name}\" ({size}).\nSend it to:",
            places, 0, False, Qt.WindowType.WindowStaysOnTopHint)
        if ok and place in (HERE, WALLPAPER, VPN):
            if kind != receive.OTHER or place == VPN or self.sure(job):
                job["to"] = place
        elif ok:
            job["to"] = others[places.index(place)]["id"]
        job["done"].set()

    def sure(self, job):
        ask_again = QMessageBox(QMessageBox.Icon.Warning, "Send a file to the main system",
                                f"\"{job['name']}\" can't be made harmless like a picture or a text can. If it's harmful and "
                                "you open it on the main system, all your boxes are in danger. It's safer to open it in a "
                                "box.\n\nIt will be put in a zip file, so that nothing opens it by itself.",
                                flags=Qt.WindowType.WindowStaysOnTopHint)
        ask_again.setTextFormat(Qt.TextFormat.PlainText)
        send = ask_again.addButton("Send it anyway", QMessageBox.ButtonRole.DestructiveRole)
        ask_again.setDefaultButton(ask_again.addButton(QMessageBox.StandardButton.Cancel))
        ask_again.exec()
        return ask_again.clickedButton() is send

    def on_sound(self, box, conn):
        """Plain sound samples (48 kHz, stereo), played while there's something to hear."""
        player, quiet = None, 0
        with conn:
            try:
                while data := conn.recv(16384):
                    if self.senses.give_sound(box["id"], data):  # it goes to the sound program instead
                        if player:
                            player.terminate()
                            player.wait()
                            player = None
                        continue
                    quiet = quiet + len(data) if data.count(0) == len(data) else 0
                    if player and (quiet > 192000 * 3 or player.poll() is not None):
                        player.stdin.close()
                        player.wait()
                        player = None
                    if quiet == 0 and player is None:
                        player = subprocess.Popen(["pacat", "--playback", "--raw", "--rate=48000", "--channels=2",
                                                   "--format=s16le", "--latency-msec=60", f"--client-name={box['label']}",
                                                   f"--stream-name={box['label']}"], stdin=subprocess.PIPE, bufsize=0)
                    if player:
                        player.stdin.write(data)
            except OSError:
                pass
            finally:
                if player:
                    player.terminate()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("mcos-boxes")
    app.setDesktopFileName("mcos-boxes")
    app.setQuitOnLastWindowClosed(False)
    for _ in range(60):
        try:
            ask({"do": "list"})
            break
        except (OSError, RuntimeError):
            time.sleep(1)
    session = Session()  # noqa: F841 - has to stay
    if shutil.which("mcos-boxes-sound"):  # ends at once when no box may hear or see anything
        QTimer.singleShot(5000, lambda: subprocess.Popen(["mcos-boxes-sound", "--background"]))
    welcomed = os.path.expanduser("~/.local/share/mcos-boxes/welcomed")
    if os.path.exists("/etc/mcos-boxes/no-internet") and not os.path.exists(welcomed):  # Secure MC OS's first start
        os.makedirs(os.path.dirname(welcomed), exist_ok=True)
        with open(welcomed, "w"):
            pass
        QTimer.singleShot(3000, lambda: subprocess.Popen(["mcos-boxes"]))
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    tick = QTimer()
    tick.start(1000)
    tick.timeout.connect(lambda: None)  # lets Python see signals
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
