#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The window filter: what stands between a box's windows and the desktop.

A box is never trusted. Everything its programs say to the desktop is taken apart here and
only passed on when it's a known message of an interface on the list below. On the way:
 - every window gets the desktop's own title bar (in the box's colour), its title starts with
   the box's name, and its app id with "mcos.box.<box>.", so no box can look like another;
 - "full screen" becomes "maximised", so a box can't draw a fake desktop over everything;
 - programs in one box share a clipboard that only exists here. The main system's clipboard is a
   different one: Ctrl+Shift+C copies from the window in front to it, Ctrl+Shift+V pastes it into
   the window in front. The keys are caught here, where only the desktop can press them.
Screenshots, watching the keyboard, managing windows and so on aren't on the list, so a box
isn't even told that they exist.

    wlfilter.py <memory shared with the box> <box id> <box name> [--fullscreen]

Its input is a socket over which it gets a connection for every program of the box. Its output
is a + for every window that opens and a - for every one that closes.
"""
import ctypes
import ctypes.util
import hashlib
import json
import os
import re
import select
import signal
import socket
import struct
import sys
import time

from protocol import INTERFACES
from wire import KILL, POOL_SIZE, SERVER_IDS, SHARED, SHARED_SIZE, Refused, Side, Wire, pack, unpack

ALLOWED = {
    "wl_compositor", "wl_subcompositor", "wl_shm", "wl_seat", "wl_output", "wl_data_device_manager",
    "xdg_wm_base", "wp_viewporter", "wp_presentation", "wp_fractional_scale_manager_v1",
    "wp_cursor_shape_manager_v1", "wp_single_pixel_buffer_manager_v1", "zxdg_output_manager_v1",
}
DECORATION = "zxdg_decoration_manager_v1"
GTK_DECORATION = "org_kde_kwin_server_decoration_manager"
FAKES = {0: DECORATION, 1 << 30: GTK_DECORATION}  # these only exist between the box and us
TAG = "application/x-mcos-box-"
TEXT = ("text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "STRING", "TEXT")
PICTURE = "image/png"
MAX_COPY = 64 << 20
# these have their own copy and paste on Ctrl+Shift+C and V, because Ctrl+C stops a program in them
TERMINAL = re.compile(r"foot(client)?|.*(terminal|konsole|kitty|alacritty|ptyxis|console|kgx|terminator|tilix|wezterm"
                      r"|ghostty|sakura|xterm|urxvt|guake|yakuake|tilda|cool-retro-term).*", re.I)
CTRL, SHIFT, LOCKS = 4, 1, 2 | 16  # Caps Lock and Num Lock don't matter
libc = ctypes.CDLL(None, use_errno=True)

REQUESTS = {i: {m[0]: n for n, m in enumerate(v[1])} for i, v in INTERFACES.items()}
EVENTS = {i: {m[0]: n for n, m in enumerate(v[2])} for i, v in INTERFACES.items()}


class Obj:
    __slots__ = ("iface", "cid", "sid", "data")

    def __init__(self, iface, cid=None, sid=None):
        self.iface, self.cid, self.sid, self.data = iface, cid, sid, None


class Ids:
    """Gives out object numbers the way libwayland does: the lowest free one."""
    def __init__(self, first):
        self.next, self.free = first, []

    def take(self):
        if self.free:
            return self.free.pop()
        self.next += 1
        return self.next - 1

    def give(self, n):
        self.free.append(n)


def give_back(fd, at, size):
    """The memory of a picture that isn't shown any more goes back to the computer."""
    libc.fallocate(fd, 3, ctypes.c_long(at), ctypes.c_long(size))  # KEEP_SIZE | PUNCH_HOLE


def key_codes(keymap):
    """{key code: "c" or "v"} for this keyboard layout; layouts without Latin letters use another group's."""
    codes = {46: "c", 47: "v"}
    try:
        xkb = ctypes.CDLL(ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0")
        P, U, I = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
        for name, back, kinds in (("xkb_context_new", P, [I]), ("xkb_context_unref", None, [P]),
                                  ("xkb_keymap_new_from_string", P, [P, ctypes.c_char_p, I, I]),
                                  ("xkb_keymap_unref", None, [P]), ("xkb_keymap_num_layouts", U, [P]),
                                  ("xkb_keymap_key_get_syms_by_level", I, [P, U, U, U, ctypes.POINTER(ctypes.POINTER(U))])):
            f = getattr(xkb, name)
            f.restype, f.argtypes = back, kinds
        context = xkb.xkb_context_new(0)
        layout = xkb.xkb_keymap_new_from_string(context, keymap.split(b"\0")[0], 1, 0)
        if layout:
            found, syms = {}, ctypes.POINTER(U)()
            for group in range(xkb.xkb_keymap_num_layouts(layout)):
                for key in range(9, 256):
                    if xkb.xkb_keymap_key_get_syms_by_level(layout, key, group, 0, ctypes.byref(syms)) == 1:
                        letter = {0x63: "c", 0x76: "v"}.get(syms[0])
                        if letter and letter not in found.values():
                            found[key - 8] = letter
            if len(found) == 2:
                codes = found
            xkb.xkb_keymap_unref(layout)
        xkb.xkb_context_unref(context)
    except (OSError, AttributeError):
        pass
    return codes


def clean(text, limit=200):
    """A title without line breaks, direction tricks or other invisible characters."""
    return "".join(c if c.isprintable() else " " for c in text or "")[:limit]


class Filter:
    def __init__(self, client, server, others, memory, box, name, fullscreen=False):
        self.client, self.server = Wire(client), Side(server)
        self.others, self.memory = others, memory  # the other programs' filters, the pictures
        self.inner = None      # the box's own clipboard: [mimes]
        self.inner_at = self.main_at = 0
        self.source = None     # this program's data source, while it's the box's clipboard
        self.offers = {}       # our own offers to the box: {offer: "inner" or the desktop's offer}
        self.reading = {}      # fd: [data, what to do with it]
        self.writing = {}      # fd: data
        self.exported = {}     # what we put in the main system's clipboard: {source: {mime: data}}
        self.timers = []       # (when, what)
        self.keyboards = {}    # keyboard: [codes, modifiers]
        self.pressed, self.copying, self.pasting = None, None, False
        self.managers = []
        self.killed = 0        # when Alt+F4 was pressed
        self.box, self.name, self.fullscreen = box, name, fullscreen
        display = Obj("wl_display", 1, 1)
        self.by_cid, self.by_sid = {1: display}, {1: display}
        self.sids, self.cids = Ids(2), Ids(SERVER_IDS)
        self.globals = {}  # number: (interface, version)
        self.decoration = None  # our own decoration manager
        self.own_registry = None
        self.focused = None    # the surface with the keyboard
        self.devices = set()
        self.shown = 0  # how many windows are there
        # our own registry: the decoration manager is used by us, not by the box
        self.own_registry = self.make("wl_registry", None)
        self.to_server(display, "get_registry", self.own_registry.sid)

    def count(self, sign, times=1):
        """Tells the session program (which reads our output) that windows came or went."""
        self.shown += times if sign == b"+" else -times
        if times:
            os.write(1, sign * times)

    # --- objects
    def make(self, iface, cid):
        obj = Obj(iface, cid, self.sids.take())
        self.by_sid[obj.sid] = obj
        if cid is not None:
            if not 0 < cid < SERVER_IDS or cid in self.by_cid:
                raise Refused(f"object number {cid} taken or not allowed")
            self.by_cid[cid] = obj
        return obj

    def to_server(self, obj, name, *args):
        op = REQUESTS[obj.iface][name]
        body, fds = pack(INTERFACES[obj.iface][1][op][1], args)
        self.server.send(obj.sid, op, body, fds)

    def to_client(self, obj, name, *args):
        op = EVENTS[obj.iface][name]
        body, fds = pack(INTERFACES[obj.iface][2][op][1], args)
        self.client.send(obj.cid, op, body, fds)

    # --- from the box
    def request(self, cid, op, body):
        obj = self.by_cid.get(cid)
        if obj is None:
            raise Refused(f"unknown object {cid}")
        if obj in self.offers:
            return self.own_offer(obj, op, body)
        requests = INTERFACES[obj.iface][1]
        if op >= len(requests):
            raise Refused(f"unknown request {obj.iface}.{op}")
        name, kinds, makes, ends = requests[op]
        if (obj.iface, name) == ("wl_registry", "bind"):
            return self.bind(obj, body)
        args = unpack(kinds, body, self.client.fds)
        for k, a in zip(kinds, args):
            if k == "h" and (a == SHARED) != (name == "create_pool"):
                raise Refused("a file in the wrong place")
        if "decoration" in obj.iface:
            return self.fake_decoration(obj, name, args)
        # what's changed or refused
        if obj.iface == "xdg_toplevel":
            if name == "set_title":
                args[0] = f"[{self.name}] {clean(args[0])}"
                obj.data["titled"] = True
            elif name == "set_app_id":
                obj.data["app"] = args[0] or ""
                args[0] = f"mcos.box.{self.box}.{clean(args[0])}"
            elif name == "set_fullscreen" and not self.fullscreen:
                return self.to_server(obj, "set_maximized")
            elif name == "unset_fullscreen" and not self.fullscreen:
                return self.to_server(obj, "unset_maximized")
            elif name == "destroy":
                self.to_server(obj.data["deco"], "destroy")
                self.count(b"-")
        elif obj.iface == "wl_shm":
            if args[2] != POOL_SIZE:
                raise Refused("bad size of the shared memory")
            args[1] = os.dup(self.memory)
        elif obj.iface == "wl_shm_pool" and name == "resize":
            raise Refused("the shared memory can't be resized")
        elif obj.iface == "wl_shm_pool" and name == "create_buffer":
            _, at, _, height, stride, _ = args
            if at < 0 or height <= 0 or stride <= 0 or at + height * stride > POOL_SIZE:
                raise Refused("a picture outside the shared memory")
        elif obj.iface == "wl_data_source" and name == "offer":
            if (args[0] or "").startswith(TAG) or len(obj.data) >= 100:
                return None
            obj.data.append(clean(args[0]))
        elif obj.iface == "wl_data_source" and name == "destroy" and obj is self.source:
            self.source = None
            self.tell({"copied": None})
        elif obj.iface == "wl_data_device" and name == "set_selection":
            return self.copied(args[0])
        # object numbers: ours instead of the box's
        new = None
        for n, k in enumerate(kinds):
            if k == "o" and args[n]:
                other = self.by_cid.get(args[n])
                if other is None or other.sid is None:
                    raise Refused(f"unknown object {args[n]} in {obj.iface}.{name}")
                args[n] = other.sid
            elif k == "n":
                if makes not in INTERFACES:
                    raise Refused(f"{obj.iface}.{name} isn't allowed")
                new = self.make(makes, args[n])
                args[n] = new.sid
        self.to_server(obj, name, *args)
        if name == "destroy" and obj is self.focused:
            self.focused = None
        if obj.iface == "wl_keyboard" and ends:
            self.keyboards.pop(obj, None)
        if ends:
            obj_data, obj.data = obj.data, None
            self.devices.discard(obj)
            if obj.iface == "wl_data_device" and obj_data:
                self.drop_offer(obj_data)
            if obj.iface == "wl_buffer":
                obj.data = obj_data
            if obj.sid >= SERVER_IDS:  # made by the desktop: free as soon as it's ended
                del self.by_sid[obj.sid], self.by_cid[obj.cid]
                self.cids.give(obj.cid)
        if new is None:
            return None
        if new.iface == "xdg_surface":
            new.data = self.by_sid[args[1]]
        elif new.iface == "wl_buffer" and obj.iface == "wl_shm_pool":
            new.data = (at, height * stride)
        elif new.iface == "wl_keyboard":
            self.keyboards[new] = [{}, None]
        elif new.iface == "xdg_toplevel":
            if self.decoration is None:
                raise Refused("the desktop has no title bars")
            deco = self.make("zxdg_toplevel_decoration_v1", None)
            new.data = {"deco": deco, "titled": False, "app": "", "surface": obj.data}
            self.count(b"+")
            self.to_server(self.decoration, "get_toplevel_decoration", deco.sid, new.sid)
            self.to_server(deco, "set_mode", 2)
            self.to_server(new, "set_title", f"[{self.name}]")
            self.to_server(new, "set_app_id", f"mcos.box.{self.box}.")
        elif new.iface == "wl_data_source":
            new.data = []
            self.to_server(new, "offer", TAG + self.box)
        elif new.iface == "wl_data_device":
            self.devices.add(new)
            if self.focused:
                self.show_inner(new)
        return None

    def bind(self, registry, body):
        number, iface, version, cid = unpack("usun", body, self.client.fds)
        if iface == FAKES.get(number) and self.decoration:
            obj = Obj(iface, cid)
            if not 0 < cid < SERVER_IDS or cid in self.by_cid:
                raise Refused("object number taken")
            self.by_cid[cid] = obj
            if iface == GTK_DECORATION:
                self.to_client(obj, "default_mode", 2)
            return
        known = self.globals.get(number)
        if known is None or known[0] != iface or not 0 < version <= known[1]:
            raise Refused(f"asked for {iface!r}, which isn't on offer")
        obj = self.make(iface, cid)
        if iface == "wl_data_device_manager":
            self.managers.append(obj)
        body = struct.pack("=I", number) + pack("sun", (iface, version, obj.sid))[0]
        self.server.send(registry.sid, 0, body)

    def fake_decoration(self, obj, name, args):
        """The box may ask who draws the title bars. The answer is always: the desktop."""
        if name in ("destroy", "release"):
            del self.by_cid[obj.cid]
            self.to_client(self.by_cid[1], "delete_id", obj.cid)
        elif name in ("get_toplevel_decoration", "create"):
            cid = args[0]
            if not 0 < cid < SERVER_IDS or cid in self.by_cid:
                raise Refused("object number taken")
            gtk = name == "create"
            deco = self.by_cid[cid] = Obj(GTK_DECORATION[:-8] if gtk else "zxdg_toplevel_decoration_v1", cid)
            self.to_client(deco, "mode" if gtk else "configure", 2)

    # --- from the desktop
    def event(self, sid, op, body):
        obj = self.by_sid.get(sid)
        if obj is None:
            raise RuntimeError(f"event for unknown object {sid}")
        name, kinds, makes, _ = INTERFACES[obj.iface][2][op]
        args = unpack(kinds, body, self.server.fds)
        if obj.iface == "wl_display" and name == "delete_id":
            gone = self.by_sid.pop(args[0], None)
            if gone is not None and gone.iface == "wl_buffer" and gone.data:
                give_back(self.memory, *gone.data)
            self.sids.give(args[0])
            if gone is not None and gone.cid is not None:
                self.by_cid.pop(gone.cid, None)
                self.to_client(obj, "delete_id", gone.cid)
            return
        if obj.iface == "wl_display" and name == "error":
            other = self.by_sid.get(args[0])
            args[0] = other.cid if other and other.cid else 1
            print(f"{self.box}: the desktop refused: {args[2]}", file=sys.stderr)
            self.to_client(obj, "error", *args)
            return
        if obj.iface == "wl_registry":
            return self.registry_event(obj, name, args)
        if obj.iface in ("wl_data_device", "wl_data_offer") and self.clipboard(obj, name, args):
            return
        if obj.iface == "wl_data_source" and name in ("send", "target") and (args[0] or "").startswith(TAG):
            if name == "send":
                os.close(args[1])
            return
        if obj.iface == "wl_keyboard" and self.keyboard(obj, name, args):
            return
        if obj in self.exported:
            if name == "send" and args[0] in self.exported[obj]:
                os.set_blocking(args[1], False)
                self.writing[args[1]] = self.exported[obj][args[0]]
                return
            if name == "cancelled":
                del self.exported[obj]
                self.to_server(obj, "destroy")
        if obj.cid is None:  # one of our own
            for k, v in zip(kinds, args):
                if k == "h":
                    os.close(v)
            return
        for n, k in enumerate(kinds):
            if k == "o" and args[n]:
                other = self.by_sid.get(args[n])
                args[n] = other.cid if other and other.cid else 0
            elif k == "n":
                raise RuntimeError(f"{obj.iface}.{name} makes an object")
        self.to_client(obj, name, *args)

    def registry_event(self, obj, name, args):
        if name == "global_remove":
            if obj.cid is not None and args[0] in self.globals:
                self.to_client(obj, name, *args)
            return
        number, iface, version = args
        if obj is self.own_registry:
            if iface == DECORATION:
                self.decoration = self.make(DECORATION, None)
                self.server.send(obj.sid, 0, struct.pack("=I", number)
                                 + pack("sun", (iface, 1, self.decoration.sid))[0])
            return
        if iface == DECORATION:
            for n, fake in FAKES.items():
                self.to_client(obj, "global", n, fake, 1)
        elif iface in ALLOWED:
            version = min(version, INTERFACES[iface][0])
            self.globals[number] = (iface, version)
            self.to_client(obj, "global", number, iface, version)

    # --- copy and paste: what the desktop offers. The box isn't told until the user pastes.
    def clipboard(self, obj, name, args):
        if obj.iface == "wl_data_offer":
            if obj.cid is not None:
                return False
            obj.data.append((name, args))
            return True
        if name == "data_offer":
            offer = Obj("wl_data_offer", None, args[0])
            offer.data = []
            self.by_sid[offer.sid] = offer
            return True
        if name not in ("selection", "enter"):
            return False
        offer = self.by_sid.get(args[-1]) if args[-1] else None
        if name == "selection":
            if obj.data:
                self.drop_offer(obj.data)
            obj.data = offer
            if offer:
                self.look_at(offer)
            return True
        shown = 0  # something is dragged over a window: only from the box itself
        if offer:
            if ("offer", [TAG + self.box]) in offer.data:
                shown = self.show_offer(obj, offer)
            else:
                self.drop_offer(offer)
        surface = self.by_sid.get(args[1])
        args[1] = surface.cid if surface and surface.cid else 0
        self.to_client(obj, name, *args[:-1], shown)
        return True

    def show_offer(self, device, offer):
        offer.cid = self.cids.take()
        self.by_cid[offer.cid] = offer
        self.to_client(device, "data_offer", offer.cid)
        for name, args in offer.data:
            if not (name == "offer" and args[0].startswith(TAG)):
                self.to_client(offer, name, *args)
        offer.data = None
        return offer.cid

    def drop_offer(self, offer):
        if self.by_sid.pop(offer.sid, None):
            self.to_server(offer, "destroy")

    def look_at(self, offer):
        """Finds out whether the main system's clipboard changed: it's offered again at every click."""
        mimes = sorted(a[0] for n, a in offer.data if n == "offer")
        text = next((m for m in TEXT if m in mimes), None)

        def seen(data):
            self.tell({"main": hashlib.sha256(repr((mimes, data)).encode()).hexdigest()})
        if text:
            self.read_pipe(lambda w: self.to_server(offer, "receive", text, w), seen)
        else:
            seen(None)

    # --- the box's own clipboard, shared with its other programs through the parent process
    def tell(self, what, fds=()):
        socket.send_fds(self.others, [json.dumps(what).encode()], fds)
        for fd in fds:
            os.close(fd)

    def told(self):
        data, fds, _, _ = socket.recv_fds(self.others, 1 << 20, 1)
        if not data:
            raise ConnectionResetError
        what = json.loads(data)
        if "give" in what:
            if self.source and what["give"] in self.source.data:
                self.to_client(self.source, "send", what["give"], fds[0])
            else:
                os.close(fds[0])
        elif "main_at" in what:
            self.main_at = what["main_at"]
        else:
            if self.source and not what["yours"]:
                source, self.source = self.source, None
                self.to_client(source, "cancelled")
            self.inner, self.inner_at, self.pasting = what["inner"], what["at"], False
            if self.focused:
                for device in self.devices:
                    self.show_inner(device)
            if self.copying and what["yours"]:  # some programs copy in several steps: after the last one
                serial, at = self.copying, self.inner_at
                self.timers.append((time.monotonic() + 0.15, lambda: self.copying == serial and self.inner_at == at
                                    and self.export()))

    def copied(self, cid):
        source = self.by_cid.get(cid) if cid else None
        if cid and (source is None or source.iface != "wl_data_source" or source.data is None):
            raise Refused("copied something that isn't there")
        old, self.source = self.source, source
        if old and old is not source:
            self.to_client(old, "cancelled")
        self.tell({"copied": source.data if source else None})

    def own_offer(self, offer, op, body):
        name, kinds, _, ends = INTERFACES["wl_data_offer"][1][op]
        args = unpack(kinds, body, self.client.fds)
        what = self.offers[offer]
        if name == "receive":
            if args[1] == SHARED:
                raise Refused("a file in the wrong place")
            if what == "inner" and self.inner:
                self.tell({"want": clean(args[0])}, [args[1]])
            elif isinstance(what, Obj) and self.by_sid.get(what.sid) is what:
                self.to_server(what, "receive", args[0], args[1])
            else:
                os.close(args[1])
        elif ends:
            del self.offers[offer], self.by_cid[offer.cid]
            self.cids.give(offer.cid)

    def show(self, device, what, mimes):
        """Tells the box what's in its clipboard now."""
        if not mimes:
            return self.to_client(device, "selection", 0)
        offer = Obj("wl_data_offer", self.cids.take())
        self.by_cid[offer.cid], self.offers[offer] = offer, what
        self.to_client(device, "data_offer", offer.cid)
        for m in mimes:
            self.to_client(offer, "offer", m)
        return self.to_client(device, "selection", offer.cid)

    def show_inner(self, device):
        self.show(device, "inner", self.inner)

    # --- Ctrl+Shift+C and Ctrl+Shift+V
    def keyboard(self, obj, name, args):
        """The keys of the desktop's keyboard on their way to the box. True: not passed on."""
        known = self.keyboards.setdefault(obj, [{}, None])
        if name == "keymap":
            known[0] = key_codes(os.pread(args[1], min(args[2], 4 << 20), 0))
        elif name == "enter":
            self.focused = self.by_sid.get(args[1])
            if self.focused and not self.pasting:
                for device in self.devices:
                    self.show_inner(device)
        elif name == "leave":
            self.focused = self.pressed = None
        elif name == "modifiers":
            known[1] = args
        elif name == "key":
            serial, when, key, down = args
            if self.pressed and self.pressed[0] == key:
                if not down and serial != self.pressed[1]:
                    self.timers.append((0, lambda: setattr(self, "pressed", None)))  # for every keyboard object
                return True
            mods = known[1]
            if down == 1 and mods and (mods[1] | mods[2]) & ~LOCKS == CTRL | SHIFT and key in known[0]:
                self.pressed = (key, serial)
                self.shortcut(known[0][key], serial, when, key)
                return True
        return False

    def shortcut(self, letter, serial, when, key):
        app = next((o.data["app"] for o in self.by_sid.values() if o.iface == "xdg_toplevel" and o.data
                    and o.data["surface"] is self.focused), "")
        terminal = bool(TERMINAL.fullmatch(app.rsplit("/", 1)[-1]))
        if letter == "c":
            self.copying = serial
            # nothing new was copied: then it's what the box copied before
            self.timers.append((time.monotonic() + 0.8, lambda: self.copying == serial and self.export()))
        else:
            offers = [d for d in self.devices if d.data]
            if not terminal and not offers:
                return
            if offers and not (terminal and self.inner and self.inner_at > self.main_at):
                self.pasting = True
                for d in offers:
                    self.show(d, d.data, [a[0] for n, a in d.data.data if n == "offer" and not a[0].startswith(TAG)])
                self.timers.append((time.monotonic() + 3, self.pasted))
        for board, (_, mods) in self.keyboards.items():
            if not terminal:
                self.to_client(board, "modifiers", serial, CTRL, 0, mods[3] & LOCKS, mods[4])
            self.to_client(board, "key", serial, when, key, 1)
            self.to_client(board, "key", serial, when, key, 0)
            if not terminal:
                self.to_client(board, "modifiers", *mods)

    def pasted(self):
        """The box can't look at the main system's clipboard any longer."""
        for offer, what in self.offers.items():
            if what != "inner":
                self.offers[offer] = None
        if self.pasting:
            self.pasting = False
            for device in self.devices:
                self.show_inner(device)

    def export(self, tries=3):
        """Puts the box's clipboard in the main system's: text and pictures only."""
        serial, self.copying = self.copying, None
        mimes = [m for m in (next((m for m in TEXT if m in (self.inner or [])), None), PICTURE) if m in (self.inner or [])]
        got = {}

        def have(mime, data):
            got[mime] = data
            if len(got) < len(mimes):
                return
            out = {m: d for m, d in got.items() if d}
            if not out and tries and not self.copying:  # the program was still busy with it
                self.copying = serial
                self.timers.append((time.monotonic() + 0.3, lambda: self.copying == serial and self.export(tries - 1)))
            if out and self.managers and self.devices:
                for t in TEXT:
                    if t in out:
                        out.update(dict.fromkeys(TEXT, out[t]))
                        break
                source = self.make("wl_data_source", None)
                self.to_server(self.managers[0], "create_data_source", source.sid)
                for m in out:
                    self.to_server(source, "offer", m)
                self.exported[source] = out
                self.to_server(next(iter(self.devices)), "set_selection", source.sid, serial)
        for m in mimes:
            self.read_pipe(lambda w, m=m: self.tell({"want": m}, [w]), lambda data, m=m: have(m, data))

    def read_pipe(self, start, done):
        r, w = os.pipe()
        os.set_blocking(r, False)
        self.reading[r] = [bytearray(), done]
        start(w)
        self.timers.append((time.monotonic() + 10, lambda: r in self.reading and self.reading[r][1] is done
                            and self.end_pipe(r, False)))

    def end_pipe(self, fd, whole=True):
        data, done = self.reading.pop(fd)
        os.close(fd)
        done(bytes(data) if whole else None)

    def pipes(self, events):
        for fd in [f for f in self.reading if events.get(f)]:
            data = os.read(fd, 1 << 20)
            self.reading[fd][0].extend(data)
            if not data or len(self.reading[fd][0]) > MAX_COPY:
                self.end_pipe(fd, not data)
        for fd in [f for f in self.writing if events.get(f)]:
            try:
                self.writing[fd] = self.writing[fd][os.write(fd, self.writing[fd]):]
            except OSError:
                self.writing[fd] = b""
            if not self.writing[fd]:
                del self.writing[fd]
                os.close(fd)
        for t in [t for t in self.timers if t[0] <= time.monotonic()]:
            self.timers.remove(t)
            t[1]()

    # --- Alt+F4: the desktop sends this process a signal
    def end_program(self):
        """The box kills the program the window is from. A box that doesn't loses the connection."""
        if self.killed and time.monotonic() - self.killed < 10:
            raise ConnectionResetError
        self.killed = time.monotonic()
        self.client.frame(KILL)

    # --- the loop
    def run(self):
        c, s = self.client, self.server
        wake, pressed = os.pipe()
        os.set_blocking(pressed, False)
        signal.signal(signal.SIGUSR1, lambda *_: os.write(pressed, b"!"))
        ready = False  # the box waits until our decoration manager is there
        try:
            while True:
                s.flush()
                c.flush()
                poll = select.poll()
                if ready:
                    c.watch(poll)
                s.watch(poll)
                poll.register(self.others, select.POLLIN)
                poll.register(wake, select.POLLIN)
                for fd in self.reading:
                    poll.register(fd, select.POLLIN)
                for fd in self.writing:
                    poll.register(fd, select.POLLOUT)
                wait = max(0, min(t[0] for t in self.timers) - time.monotonic()) * 1000 + 1 if self.timers else None
                events = dict(poll.poll(wait))
                if events.get(self.others.fileno()):
                    self.told()
                if events.get(wake):
                    os.read(wake, 64)
                    self.end_program()
                more = s.ready(events)
                for m in s.messages():
                    self.event(*m)
                if not more:
                    c.flush()
                    return
                ready = ready or self.decoration is not None
                if c.sock.fileno() in events or c.readers or c.writers:
                    more = c.ready(events)
                    for m in c.messages():
                        self.request(*m)
                    if not more:
                        return
                self.pipes(events)
        except Refused as e:
            print(f"{self.box}: window closed: {e}", file=sys.stderr)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.count(b"-", self.shown)


def desktop_socket():
    display = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
    sock = socket.socket(socket.AF_UNIX)
    sock.connect(os.path.join(os.environ["XDG_RUNTIME_DIR"], display))
    return sock


def program(conn, others, path, box, name, fullscreen):
    """In a process of its own, so one program can't slow down or break another."""
    code = 0
    try:
        memory = os.open(path, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
        if os.fstat(memory).st_size < SHARED_SIZE:
            raise RuntimeError("the shared memory is too small")
        Filter(conn, desktop_socket(), others, memory, box, name, fullscreen).run()
    except Exception:  # noqa: BLE001 - a broken program must not take the rest along
        import traceback
        traceback.print_exc()
        code = 1
    os._exit(code)


def main():
    path, box, name = sys.argv[1:4]
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)  # only a program's own process does something with it
    new = socket.socket(fileno=0)
    last = None  # who changed the clipboard: a program that empties it and copies again isn't told to stop
    programs, owner, inner, inner_at, main, main_at = {}, None, None, 0, None, 0  # {socket number: socket}

    def tell(what, fds=(), to=None):
        for n, s in list(programs.items()):
            if to in (None, n):
                try:
                    more = {"yours": n == last} if "inner" in what else {}
                    socket.send_fds(s, [json.dumps({**what, **more}).encode()], fds, socket.MSG_DONTWAIT)
                except OSError:
                    pass  # it's ending, or doesn't listen

    while True:
        poll = select.poll()
        poll.register(new, select.POLLIN)
        for s in programs.values():
            poll.register(s, select.POLLIN)
        for fd, _ in poll.poll():
            if fd == new.fileno():
                data, fds, _, _ = socket.recv_fds(new, 16, 1)
                if not data:
                    return
                ours, its = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                if os.fork() == 0:
                    ours.close()
                    new.close()
                    for s in programs.values():
                        s.close()
                    program(socket.socket(fileno=fds[0]), its, path, box, name, "--fullscreen" in sys.argv[4:])
                its.close()
                os.close(fds[0])
                programs[ours.fileno()] = ours
                tell({"main_at": main_at}, to=ours.fileno())
                tell({"inner": inner, "at": inner_at}, to=ours.fileno())
                continue
            try:
                data, fds, _, _ = socket.recv_fds(programs[fd], 1 << 20, 1)
            except OSError:
                data, fds = b"", []
            what = json.loads(data) if data else {}
            if not data:
                programs.pop(fd).close()
                os.waitpid(-1, os.WNOHANG)
            if "copied" in what or not data and fd == owner:
                if what.get("copied") or fd == owner:
                    inner, inner_at = what.get("copied"), time.monotonic()
                    owner, last = fd if inner else None, fd
                    tell({"inner": inner, "at": inner_at})
            elif "want" in what and owner is not None:
                tell({"give": what["want"]}, fds, owner)
            elif "main" in what and what["main"] != main:
                main, main_at = what["main"], time.monotonic()
                tell({"main_at": main_at})
            for f in fds:
                os.close(f)


if __name__ == "__main__":
    main()
