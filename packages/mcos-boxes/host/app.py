#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""MC-OS Boxes: the window where boxes are made and programs are installed.

    mcos-boxes                          the window
    mcos-boxes launch BOX PROGRAM       start a program in a box
    mcos-boxes throwaway [PROGRAM]      a new box that's deleted when its last window closes
    mcos-boxes list | create NAME [COLOUR] [BRIDGE|none] | remove BOX | start BOX | stop BOX
    mcos-boxes install BOX PROGRAM... | uninstall BOX PROGRAM... | update [BOX] | reset BOX
    mcos-boxes usb | usb give DEVICE BOX | usb take DEVICE    USB devices, and which box has them
    mcos-boxes bridges | bridge add NAME [normal|tor|vpn FILE] | bridge vpn BRIDGE FILE
    mcos-boxes bridge rename BRIDGE NAME | bridge remove BRIDGE
    mcos-boxes no-internet on|off       take the internet away from the main system (needs a restart)
"""
import os
import subprocess
import sys
import threading

import vpnfile
from common import COLOURS, INTERNET, KINDS, NO_NET, ask

NEW_BOXES = [("Personal", "blue", "normal"), ("Private", "purple", "tor"), ("Offline", "grey", "none")]


def net_name(net, bridges):
    if net == NO_NET:
        return "No internet"
    b = next((b for b in bridges if b["id"] == net), None)
    return "No internet: its bridge is gone" if b is None else b["name"] + (
        " (through Tor)" if b["kind"] == "tor" and "tor" not in b["name"].lower() else " (VPN)" if b["kind"] == "vpn" else "")


def gui():
    from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
    from PyQt6.QtGui import QColor, QIcon, QPixmap
    from PyQt6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
        QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

    class Job(QObject):
        """A request to the service in the background, with its progress and answer as signals."""
        progress, done, failed = pyqtSignal(dict), pyqtSignal(object), pyqtSignal(str)
        alive = set()

        def __init__(self, request):
            super().__init__()
            Job.alive.add(self)
            self.request = request

        def start(self):
            threading.Thread(target=self.work, daemon=True).start()
            return self

        def work(self):
            try:
                self.done.emit(ask(self.request, self.progress.emit))
            except (OSError, RuntimeError, ValueError) as e:
                self.failed.emit(str(e) if isinstance(e, RuntimeError)
                                 else "The boxes service isn't running. Restart the computer and try again.")

    def dot(colour):
        pix = QPixmap(20, 20)
        pix.fill(QColor(*COLOURS[colour]))
        return QIcon(pix)

    def plain(text):  # text that came from a box or the internet is never treated as HTML
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    class Programs(QDialog):
        """Debian's programs, searched on the main system in Debian's own signed list."""
        def __init__(self, parent, box):
            super().__init__(parent)
            self.box = box
            self.setWindowTitle(f"Install programs in {box['label']}")
            self.resize(620, 560)
            box_layout = QVBoxLayout(self)
            self.search = QLineEdit(placeholderText="Search, for example: vlc, photo editor, office")
            self.list = QListWidget()
            self.list.setIconSize(self.list.iconSize() * 2)
            self.list.itemSelectionChanged.connect(self.selected)
            self.list.itemActivated.connect(lambda _: self.install())
            self.about = plain("")
            self.button = QPushButton("Install", enabled=False, clicked=self.install)
            for w in (self.search, self.list, self.about, plain(
                    "Got a .deb file, like Discord or Chrome? Download it with the box's own browser and double-click it."
                    ), self.button):
                box_layout.addWidget(w)
            self.timer = QTimer(self, singleShot=True, interval=250)
            self.timer.timeout.connect(self.find)
            self.search.textChanged.connect(lambda: self.timer.start())
            self.pool, self.asked = None, False

        def find(self):
            import gi
            gi.require_version("AppStream", "1.0")
            from gi.repository import AppStream
            if self.pool is None:
                self.pool = AppStream.Pool()
                self.pool.load()
            self.list.clear()
            text = self.search.text().strip()
            if len(text) < 2:
                return
            found = self.pool.search(text)
            found = found.as_array() if hasattr(found, "as_array") else found
            seen = set()
            for c in found:
                package = c.get_pkgname()
                if c.get_kind() != AppStream.ComponentKind.DESKTOP_APP or not package or package in seen:
                    continue
                seen.add(package)
                item = QListWidgetItem(f"{c.get_name()}\n{c.get_summary() or ''}")
                item.setData(Qt.ItemDataRole.UserRole, package)
                icon = c.get_icon_by_size(64, 64)
                item.setIcon(QIcon(icon.get_filename()) if icon and icon.get_filename()
                             else QIcon.fromTheme("application-x-executable"))
                self.list.addItem(item)
                if len(seen) >= 60:
                    break
            if seen:
                return
            if os.path.isdir("/var/lib/swcatalog/yaml") and os.listdir("/var/lib/swcatalog/yaml"):
                self.about.setText("Nothing found with that name.")
            elif not self.asked:  # first time: get the list, then search again
                self.asked = True
                self.about.setText("Downloading Debian's list of programs, this takes a minute…")
                job = Job({"do": "programs"})
                job.done.connect(self.again)
                job.failed.connect(lambda _: self.about.setText(
                    "Couldn't download the list of programs. Check the internet, then search again."))
                job.failed.connect(lambda _: setattr(self, "asked", False))
                job.start()

        def again(self, _=None):
            self.pool = None
            self.about.setText("")
            self.find()

        def selected(self):
            items = self.list.selectedItems()
            self.button.setEnabled(bool(items))
            self.about.setText(items[0].text().replace("\n", ": ", 1) if items else "")

        def install(self):
            items = self.list.selectedItems()
            if items:
                self.parent().work({"do": "install", "box": self.box["id"],
                                    "packages": [items[0].data(Qt.ItemDataRole.UserRole)]},
                                   f"Installing {items[0].text().splitlines()[0]}…",
                                   f"{items[0].text().splitlines()[0]} is in the menu now, as "
                                   f"\"{items[0].text().splitlines()[0]} ({self.box['label']})\".")
                self.accept()

    class NewBox(QDialog):
        def __init__(self, parent, bridges, box=None):
            super().__init__(parent)
            self.setWindowTitle("Settings" if box else "New box")
            form = QFormLayout(self)
            self.name = QLineEdit(box["label"] if box else "", maxLength=30, enabled=not box)
            self.colour, self.net = QComboBox(), QComboBox()
            for c in COLOURS:
                self.colour.addItem(dot(c), c.capitalize(), c)
            for net in [b["id"] for b in bridges] + [NO_NET]:
                self.net.addItem(net_name(net, bridges), net)
            self.full = QCheckBox("Its windows may fill the whole screen")
            self.full.setToolTip("Handy for videos. A box that does this could imitate your desktop.")
            if box:
                self.colour.setCurrentIndex(self.colour.findData(box["colour"]))
                self.net.setCurrentIndex(self.net.findData(box["net"]))
                self.full.setChecked(box.get("fullscreen", False))
            form.addRow("Name", self.name)
            form.addRow("Colour of its windows", self.colour)
            form.addRow("Internet", self.net)
            if box:
                form.addRow(self.full)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            form.addRow(buttons)

    class VpnFile(QWidget):
        """Where a VPN's WireGuard file goes, and how to get one."""
        def __init__(self):
            super().__init__()
            form = QFormLayout(self)
            form.setContentsMargins(0, 0, 0, 0)
            self.company, self.how = QComboBox(), plain("")
            self.company.addItems(vpnfile.COMPANIES)
            self.company.currentTextChanged.connect(self.show_how)
            self.how.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.how.setMinimumSize(420, 130)
            self.file = QPlainTextEdit(placeholderText="[Interface]\nPrivateKey = …")
            self.file.setMinimumHeight(110)
            self.key = QLineEdit(placeholderText="Only if the file has none")
            self.wrong = plain("")
            form.addRow("VPN", self.company)
            form.addRow(self.how)
            form.addRow("The file's text", self.file)
            form.addRow("", QPushButton("Open a file…", clicked=self.pick))
            form.addRow("Private key", self.key)
            form.addRow(self.wrong)
            self.show_how(self.company.currentText())

        def show_how(self, company):
            self.how.setText(vpnfile.COMPANIES[company] + "\n\nThen right-click the file in the box, choose \"Send to\" and "
                             "\"The main system, as a VPN bridge\". Or copy its text with Ctrl+Shift+C and paste it here.")

        def pick(self):
            path, _ = QFileDialog.getOpenFileName(self, "WireGuard file", os.path.expanduser("~"), "WireGuard (*.conf);;All (*)")
            if path:
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        self.file.setPlainText(f.read(vpnfile.LIMIT + 1))
                except OSError as e:
                    self.wrong.setText(f"It can't be opened: {e.strerror}")

        def good(self):
            try:
                vpnfile.parse(self.file.toPlainText(), self.key.text())
            except vpnfile.BadFile as e:
                self.wrong.setText(str(e))
                return False
            return True

        def values(self):
            return {"vpn": self.file.toPlainText(), "key": self.key.text()}

    class Bridges(QDialog):
        def __init__(self, parent):
            super().__init__(parent)
            self.setWindowTitle("Internet bridges")
            self.resize(480, 420)
            layout = QVBoxLayout(self)
            layout.addWidget(plain("Boxes on the same bridge share one internet connection, but can't reach each other. "
                                   "Every Tor bridge comes out at different addresses than the other Tor bridges. When a VPN "
                                   "stops, the boxes on its bridge have no internet until it's back."))
            self.list, self.status = QListWidget(), plain("")
            self.list.currentItemChanged.connect(lambda *_: self.picked())
            self.list.itemActivated.connect(lambda _: self.rename())
            layout.addWidget(self.list)
            layout.addWidget(self.status)
            row = QHBoxLayout()
            layout.addLayout(row)
            row.addWidget(QPushButton(QIcon.fromTheme("list-add"), "New bridge…", clicked=self.add))
            self.change = [QPushButton("Rename…", clicked=self.rename), QPushButton("Delete", clicked=self.delete),
                           QPushButton("VPN file…", clicked=self.new_file)]
            for b in self.change:
                row.addWidget(b)
            row.addStretch()
            row.addWidget(QPushButton("Close", clicked=self.accept))
            self.answers, self.shown = {}, None
            self.show_all(parent.boxes, parent.bridges)
            self.timer = QTimer(self, interval=5000)
            self.timer.timeout.connect(self.look)
            self.timer.start()
            self.look()

        def show_all(self, boxes, bridges):
            now = (boxes, bridges, dict(self.answers))
            if now == self.shown:
                return
            before, self.shown = self.picked(), now
            self.list.clear()
            for b in bridges:
                users = [x["label"] for x in boxes if x["net"] == b["id"]]
                state = ""
                if b["kind"] == "vpn" and users and str(b["number"]) in self.answers:
                    state = "  •  connected" if self.answers[str(b["number"])] else "  •  its VPN doesn't answer"
                item = QListWidgetItem(f"{net_name(b['id'], bridges)}  •  {', '.join(users) or 'no boxes'}{state}")
                item.setData(Qt.ItemDataRole.UserRole, b)
                self.list.addItem(item)
                if before and before["id"] == b["id"]:
                    self.list.setCurrentItem(item)
            self.picked()

        def picked(self):
            item = self.list.currentItem()
            b = item and item.data(Qt.ItemDataRole.UserRole)
            self.change[0].setEnabled(bool(b))
            self.change[1].setEnabled(bool(b) and b["number"] > 2)
            self.change[2].setVisible(bool(b) and b["kind"] == "vpn")
            return b

        def send(self, request):
            self.status.setText("")
            job = Job(request)
            job.done.connect(lambda _: self.look())
            job.failed.connect(self.status.setText)
            job.start()

        def look(self):
            job = Job({"do": "list"})
            job.done.connect(lambda a: (self.parent().show_list(a), self.show_all(self.parent().boxes, a["bridges"])))
            job.failed.connect(self.status.setText)
            job.start()
            if any(b["kind"] == "vpn" for b in self.parent().bridges):
                job = Job({"do": "bridge-status"})
                job.done.connect(lambda a: setattr(self, "answers", a))
                job.start()

        def add(self):
            d = QDialog(self)
            d.setWindowTitle("New bridge")
            form, name, kind = QFormLayout(d), QLineEdit(maxLength=30), QComboBox()
            for k, v in KINDS.items():
                kind.addItem(v, k)
            kind.setCurrentIndex(kind.findData("tor"))
            form.addRow("Name", name)
            form.addRow("Goes to", kind)
            vpn = VpnFile()
            form.addRow(vpn)

            def fit():
                vpn.setVisible(kind.currentData() == "vpn")
                QTimer.singleShot(0, d.adjustSize)
            kind.currentIndexChanged.connect(fit)
            fit()
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(lambda: (kind.currentData() != "vpn" or vpn.good()) and d.accept())
            buttons.rejected.connect(d.reject)
            form.addRow(buttons)
            if d.exec():
                is_vpn = kind.currentData() == "vpn"
                self.send({"do": "bridge-add", "name": name.text().strip() or (vpn.company.currentText() if is_vpn else ""),
                           "kind": kind.currentData(), **(vpn.values() if is_vpn else {})})

        def new_file(self):
            b = self.picked()
            d = QDialog(self)
            d.setWindowTitle(f"A new file for {b['name']}")
            layout, vpn = QVBoxLayout(d), VpnFile()
            layout.addWidget(vpn)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(lambda: vpn.good() and d.accept())
            buttons.rejected.connect(d.reject)
            layout.addWidget(buttons)
            if d.exec():
                self.send({"do": "bridge-vpn", "bridge": b["id"], **vpn.values()})

        def rename(self):
            b = self.picked()
            name, ok = QInputDialog.getText(self, "Rename", "Name of this bridge:", text=b["name"]) if b else ("", False)
            if ok:
                self.send({"do": "bridge-rename", "bridge": b["id"], "name": name})

        def delete(self):
            if b := self.picked():
                self.send({"do": "bridge-remove", "bridge": b["id"]})

    class Usb(QDialog):
        """Which of the plugged in USB devices this box has."""
        def __init__(self, parent, box):
            super().__init__(parent)
            self.box = box
            self.setWindowTitle(f"USB devices for {box['label']}")
            self.resize(520, 360)
            layout = QVBoxLayout(self)
            layout.addWidget(plain(f"Tick what {box['label']} may use. The main system and the other boxes can't use it then. "
                                   "It also goes there by itself when you plug it in again."))
            self.list, self.status = QListWidget(), plain("")
            self.list.itemChanged.connect(self.changed)
            layout.addWidget(self.list)
            layout.addWidget(self.status)
            layout.addWidget(QPushButton("Close", clicked=self.accept))
            self.shown = None
            self.timer = QTimer(self, interval=2000)
            self.timer.timeout.connect(self.look)
            self.timer.start()
            self.look()

        def look(self):
            job = Job({"do": "usb"})
            job.done.connect(self.show_list)
            job.failed.connect(self.status.setText)
            job.start()

        def show_list(self, devices):
            if devices == self.shown:
                return
            self.shown, labels = devices, {b["id"]: b["label"] for b in self.parent().boxes}
            self.list.blockSignals(True)
            self.list.clear()
            for d in devices:
                other = d["box"] and d["box"] != self.box["id"]
                item = QListWidgetItem(d["name"] + (f"  •  {labels.get(d['box'], 'the internet box')} has it" if other else ""))
                item.setData(Qt.ItemDataRole.UserRole, d)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if d["box"] == self.box["id"] else Qt.CheckState.Unchecked)
                self.list.addItem(item)
            self.list.blockSignals(False)
            if not devices:
                self.status.setText("Nothing is plugged in.")

        def changed(self, item):
            d, give = item.data(Qt.ItemDataRole.UserRole), item.checkState() == Qt.CheckState.Checked
            self.shown = None
            if give and d["kind"] == "input" and QMessageBox.warning(
                    self, "USB devices", f"{d['name']} may be your keyboard or mouse. In {self.box['label']} it can't control the "
                    "main system any more. Without another one you'd have to unplug it and turn the computer off.",
                    QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
                    ) != QMessageBox.StandardButton.Ok:
                return self.look()
            self.status.setText("")
            job = Job({"do": "usb-give", "device": d["id"], "box": self.box["id"] if give else None})
            job.done.connect(lambda _: self.look())
            job.failed.connect(lambda why: (self.status.setText(why), self.look()))
            job.start()
            return None

    class Wifi(QDialog):
        def __init__(self, parent):
            super().__init__(parent)
            self.setWindowTitle("Wi-Fi")
            self.resize(420, 420)
            layout = QVBoxLayout(self)
            self.status, self.list = plain("Looking for Wi-Fi…"), QListWidget()
            self.list.itemActivated.connect(self.join)
            layout.addWidget(self.status)
            layout.addWidget(self.list)
            layout.addWidget(QPushButton("Look again", clicked=self.look))
            layout.addWidget(QPushButton("Connect", clicked=lambda: self.join(self.list.currentItem())))
            self.look()

        def look(self):
            job = Job({"do": "wifi"})
            job.done.connect(self.show_list)
            job.failed.connect(self.status.setText)
            job.start()

        def show_list(self, nets):
            self.list.clear()
            for n in nets or []:
                item = QListWidgetItem(QIcon.fromTheme("network-wireless-connected-100" if n["used"]
                                                       else "network-wireless"),
                                       f"{str(n['name'])[:40]}   {int(n['signal'])}%" + ("   connected" if n["used"] else ""))
                item.setData(Qt.ItemDataRole.UserRole, n)
                self.list.addItem(item)
            self.status.setText("Double-click a network to connect." if nets else
                                "No Wi-Fi found. With a network cable, internet works by itself.")

        def join(self, item):
            if item is None:
                return
            n, password = item.data(Qt.ItemDataRole.UserRole), ""
            if n["locked"] and not n["used"]:
                password, ok = QInputDialog.getText(self, "Wi-Fi", "Password of this network:",
                                                    QLineEdit.EchoMode.Password)
                if not ok:
                    return
            self.status.setText("Connecting…")
            job = Job({"do": "wifi-join", "name": n["name"], "password": password})
            job.done.connect(lambda _: self.look())
            job.failed.connect(self.status.setText)
            job.start()

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("MC-OS Boxes")
            self.resize(760, 520)
            self.boxes, self.bridges, self.busy, self.newest = [], [], False, 0
            page = QWidget()
            self.setCentralWidget(page)
            layout = QVBoxLayout(page)
            self.warning = plain("")
            self.warning.hide()
            layout.addWidget(self.warning)
            row = QHBoxLayout()
            layout.addLayout(row)
            self.list = QListWidget()
            self.list.currentRowChanged.connect(self.show_box)
            row.addWidget(self.list, 2)
            side = QVBoxLayout()
            row.addLayout(side, 3)
            self.title, self.details = plain(""), plain("")
            font = self.title.font()
            font.setPointSizeF(font.pointSizeF() * 1.5)
            self.title.setFont(font)
            side.addWidget(self.title)
            side.addWidget(self.details)
            self.box_buttons = []
            for text, call in (("Install programs…", self.install), ("Open its files", self.files),
                               ("USB devices…", self.usb), ("Settings…", self.settings), ("Update its programs", self.update_box),
                               ("Turn off", self.stop), ("Reset… (keeps your files)", self.reset),
                               ("Delete…", self.delete)):
                b = QPushButton(text, clicked=call)
                b.setStyleSheet("text-align: left; padding: 6px 12px;")
                self.box_buttons.append(b)
                side.addWidget(b)
            side.addStretch()
            bottom = QHBoxLayout()
            layout.addLayout(bottom)
            bottom.addWidget(QPushButton(QIcon.fromTheme("list-add"), "New box…", clicked=self.new))
            bottom.addWidget(QPushButton("Throwaway browser", clicked=self.throwaway,
                                         toolTip="A browser in a new box that's deleted when you close it"))
            bottom.addWidget(QPushButton(QIcon.fromTheme("network-wired"), "Bridges…",
                                         clicked=lambda: Bridges(self).exec(),
                                         toolTip="The ways to the internet that boxes can use"))
            bottom.addWidget(QPushButton(QIcon.fromTheme("audio-input-microphone"), "Sound and cameras…",
                                         clicked=lambda: subprocess.Popen(["mcos-boxes-sound"]),
                                         toolTip="Which boxes may hear and see you"))
            self.net_button = QPushButton(QIcon.fromTheme("network-wireless"), "Wi-Fi…",
                                          clicked=lambda: Wifi(self).exec())
            bottom.addWidget(self.net_button)
            bottom.addStretch()
            self.text, self.bar = plain(""), QProgressBar()
            self.bar.hide()
            layout.addWidget(self.text)
            layout.addWidget(self.bar)
            self.timer = QTimer(self, interval=3000)
            self.timer.timeout.connect(self.refresh)
            self.timer.start()
            self.first = True
            self.refresh()

        def refresh(self):
            job = Job({"do": "list"})
            job.done.connect(self.show_list)
            job.failed.connect(self.text.setText)
            job.start()

        def show_list(self, answer):
            boxes = [b for b in answer["boxes"] if b["id"] != INTERNET]
            self.newest, self.locked = answer["newest"], answer["locked"]
            self.net_button.setVisible(answer["locked"])
            self.warning.setText(answer["problem"] or "")
            self.warning.setVisible(bool(answer["problem"]))
            if self.first and not boxes:
                self.first = False
                return self.first_boxes()
            self.first = False
            if boxes == self.boxes and answer["bridges"] == self.bridges:
                return None
            row, self.boxes, self.bridges = max(0, self.list.currentRow()), boxes, answer["bridges"]
            self.list.blockSignals(True)
            self.list.clear()
            for b in boxes:
                self.list.addItem(QListWidgetItem(dot(b["colour"]), b["label"] + ("  •  on" if b["running"] else "")))
            self.list.setCurrentRow(min(row, len(boxes) - 1))
            self.list.blockSignals(False)
            self.show_box()
            return None

        def first_boxes(self, left=None):
            left = list(NEW_BOXES) if left is None else left
            if not left:
                return self.refresh()
            name, colour, net = left.pop(0)
            return self.work({"do": "create", "label": name, "colour": colour, "net": net}, f"Making {name}…",
                             ("No network cable? Press Wi-Fi first. " if self.locked else "") +
                             "Pick a box, then press \"Install programs\". They show up in the menu.",
                             lambda _: self.first_boxes(left))

        def box(self):
            row = self.list.currentRow()
            return self.boxes[row] if 0 <= row < len(self.boxes) else None

        def show_box(self, *_):
            b = self.box()
            for button in self.box_buttons:
                button.setEnabled(bool(b) and not self.busy)
            self.title.setText(b["label"] if b else "No boxes yet")
            self.details.setText("" if not b else net_name(b["net"], self.bridges) + (
                f"\nInstalled: {', '.join(b['apps'])}" if b["apps"] else "\nNothing extra installed yet") + (
                "\nMade before boxes had a microphone, a camera and MC-Browser. Reset it to get them; your files stay."
                if b.get("agent", 1) < self.newest else ""))

        def work(self, request, text, finished="", then=None):
            if self.busy:
                QMessageBox.information(self, "MC-OS Boxes", "Something else is still being done. Try again after it.")
                return
            self.busy = True
            self.text.setText(text)
            self.bar.setRange(0, 0)
            self.bar.show()
            self.show_box()
            job = Job(request)

            def progress(p):
                if p.get("text"):
                    self.text.setText(p["text"])
                if p.get("percent") is not None:
                    self.bar.setRange(0, 100)
                    self.bar.setValue(int(p["percent"]))

            def end(message):
                self.busy = False
                self.bar.hide()
                self.text.setText(message)
                self.show_box()
                self.refresh()

            job.progress.connect(progress)
            job.done.connect(lambda answer: (end(finished), then and then(answer)))
            job.failed.connect(lambda why: (end(""), QMessageBox.warning(self, "That didn't work", why)))
            job.start()

        def new(self):
            d = NewBox(self, self.bridges)
            d.colour.setCurrentIndex(len(self.boxes) % len(COLOURS))
            if d.exec():
                self.work({"do": "create", "label": d.name.text(), "colour": d.colour.currentData(),
                           "net": d.net.currentData()}, "Making the box…", "The box is ready.")

        def settings(self):
            b = self.box()
            d = NewBox(self, self.bridges, b)
            if d.exec():
                net = d.net.currentData()
                note = "Turn the box off and on for the new internet choice." if net != b["net"] and b["running"] else ""
                self.work({"do": "set", "box": b["id"], "colour": d.colour.currentData(), "net": net,
                           "fullscreen": d.full.isChecked()}, "Saving…", note)

        def usb(self):
            Usb(self, self.box()).exec()

        def install(self):
            Programs(self, self.box()).exec()

        def files(self):
            self.work({"do": "launch", "box": self.box()["id"], "app": "thunar"}, "Opening…")

        def update_box(self):
            self.work({"do": "update", "box": self.box()["id"]}, "Updating…", "Everything in it is up to date.")

        def stop(self):
            self.work({"do": "stop", "box": self.box()["id"]}, "Turning it off…")

        def reset(self):
            b = self.box()
            if QMessageBox.question(self, "Reset", f"Make {b['label']} like new? Its programs are installed again and "
                                    "your files in it stay. Programs you installed yourself from .deb files are "
                                    "removed.") == QMessageBox.StandardButton.Yes:
                self.work({"do": "reset", "box": b["id"]}, "Resetting…", f"{b['label']} is like new.")

        def delete(self):
            b = self.box()
            if QMessageBox.warning(self, "Delete", f"Delete {b['label']} with ALL its programs and files? "
                                   "They can't be brought back.", QMessageBox.StandardButton.Yes
                                   | QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
                self.work({"do": "remove", "box": b["id"]}, "Deleting…")

        def throwaway(self):
            self.work({"do": "create", "label": free_name(self.boxes), "colour": "red", "throwaway": True},
                      "Making a throwaway box…", "",
                      lambda b: self.work({"do": "launch", "box": b["id"], "app": "mcbrowser"}, "Starting it…"))

    app = QApplication(sys.argv[:1])
    app.setApplicationName("mcos-boxes")
    app.setApplicationDisplayName("MC-OS Boxes")
    app.setDesktopFileName("mcos-boxes")
    window = Window()
    window.show()
    return app.exec()


def free_name(boxes):
    names, n = {b["label"] for b in boxes}, 1
    while f"Throwaway {n}" in names:
        n += 1
    return f"Throwaway {n}"


def say(p):
    if p.get("text"):
        print(f"\r\033[K{p['text']}", end="", file=sys.stderr, flush=True)


def tell(why):
    """An error of a program started from the menu: there's no terminal to print it in."""
    if sys.stderr.isatty() or sys.argv[1] not in ("launch", "throwaway") or not os.environ.get("WAYLAND_DISPLAY"):
        sys.exit(f"\r\033[K{why}")
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication(sys.argv[:1])
    app.setDesktopFileName("mcos-boxes")
    QMessageBox.warning(None, "MC-OS Boxes", str(why))
    sys.exit(1)


def text_of(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(vpnfile.LIMIT + 1)


def command(do, args):
    if do == "launch":
        ask({"do": "launch", "box": args[0], "app": args[1]}, say)
    elif do == "throwaway":
        box = ask({"do": "create", "label": free_name(ask({"do": "list"})["boxes"]), "colour": "red",
                   "throwaway": True})
        ask({"do": "launch", "box": box["id"], "app": args[0] if args else "mcbrowser"}, say)
    elif do == "list":
        everything = ask({"do": "list"})
        for b in everything["boxes"]:
            print(f"{b['id']:24} {'on ' if b['running'] else 'off'}  {b['colour']:7} {net_name(b['net'], everything['bridges'])}")
    elif do == "usb":
        if not args:
            for d in ask({"do": "usb"}):
                print(f"{d['id']:40} {d['box'] or '-':24} {d['name']}")
        elif args[0] == "give" and len(args) == 3 or args[0] == "take" and len(args) == 2:
            ask({"do": "usb-give", "device": args[1], "box": args[2] if args[0] == "give" else None})
        else:
            sys.exit(__doc__)
    elif do == "bridges":
        everything = ask({"do": "list"})
        for b in everything["bridges"]:
            users = [x["id"] for x in everything["boxes"] if x["net"] == b["id"] and x["id"] != INTERNET]
            print(f"{b['id']:8} {b['name']:30} {b['kind']:7} {' '.join(users)}")
    elif do == "bridge" and args[0] == "add":
        kind = (args[2:] or ["normal"])[0]
        print(ask({"do": "bridge-add", "name": args[1], "kind": kind, "vpn": text_of(args[3]) if kind == "vpn" else None}))
    elif do == "bridge" and args[0] == "vpn":
        ask({"do": "bridge-vpn", "bridge": args[1], "vpn": text_of(args[2])})
    elif do == "bridge" and args[0] == "rename":
        ask({"do": "bridge-rename", "bridge": args[1], "name": args[2]})
    elif do == "bridge" and args[0] == "remove":
        ask({"do": "bridge-remove", "bridge": args[1]})
    elif do == "create":
        box = ask({"do": "create", "label": args[0], "colour": (args[1:] or ["blue"])[0],
                   "net": (args[2:] or ["normal"])[0]})
        print(box["id"])
    elif do in ("remove", "start", "stop", "reset"):
        ask({"do": do, "box": args[0]}, say)
    elif do in ("install", "uninstall"):
        ask({"do": do, "box": args[0], "packages": args[1:]}, say)
    elif do == "update":
        for box in args or [b["id"] for b in ask({"do": "list"})["boxes"] if not b["throwaway"]]:
            ask({"do": "update", "box": box}, say)
    elif do == "apps":
        for a in ask({"do": "apps", "box": args[0]}, say):
            print(f"{a['id']:40} {a['name']}")
    elif do == "no-internet":
        ask({"do": "lockdown", "on": args[0] == "on"})
        print("Restart the computer for this to start.")
    else:
        sys.exit(__doc__)


def main():
    if len(sys.argv) < 2:
        sys.exit(gui())
    try:
        command(sys.argv[1], sys.argv[2:])
    except IndexError:
        sys.exit(__doc__)
    except FileNotFoundError as e:
        tell(f"{e.filename} isn't there." if sys.argv[1] == "bridge" else "The boxes service isn't running.")
    except (OSError, RuntimeError) as e:
        tell(e if isinstance(e, RuntimeError) else "The boxes service isn't running, or you may not use it yet: "
                                                   "log out and in once after installing MC-OS Boxes.")


if __name__ == "__main__":
    main()
