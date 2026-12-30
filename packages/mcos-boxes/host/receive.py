# SPDX-License-Identifier: GPL-3.0-or-later
"""Files from a box to the main system (runs as the user, after they agreed).

- Pictures are opened in a box made for it; only pixels come back, and the file is made anew here.
- Text is checked to be nothing but text, and never gets a name that a program would run or open as more.
- Anything else can't be made harmless. It goes into a zip, so nothing here opens it by itself, not even
  for the little preview in the file manager."""
import json
import os
import re
import shutil
import socket
import subprocess
import zipfile

from common import PICTURE_FILE, PICTURE_SIDE, SOCKET, clean

PICTURES = {".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".webp", ".gif", ".bmp", ".svg", ".svgz", ".tif", ".tiff",
            ".avif", ".heic", ".heif", ".ico", ".tga", ".xpm"}
TEXTS = {".txt", ".md", ".log", ".csv", ".conf", ".ini", ".json", ".yaml", ".yml", ".toml", ".srt", ".cfg"}
TEXT_LIMIT = 2 << 20
OTHER_LIMIT = 4 << 30
PICTURE, TEXT, OTHER = "picture", "text", "other"


class Refused(RuntimeError):
    """Something the user should read."""


def kind(name, size):
    ext = os.path.splitext(name)[1].lower()
    if ext in PICTURES and size <= PICTURE_FILE:
        return PICTURE
    return TEXT if ext in TEXTS and size <= TEXT_LIMIT else OTHER


def safe_name(name, ext=None):
    """The name a file gets here: letters, digits and a few signs, never hidden, never too long."""
    stem, old = os.path.splitext(clean(os.path.basename(str(name)), 200))
    stem = re.sub(r"[^\w .,()+-]", "_", stem).strip(" .-") or "file"
    return stem.encode()[:120].decode("utf-8", "ignore") + (old.lower() if ext is None else ext)


def new_file(folder, name):
    """Opens a file that wasn't there yet: (file, path)"""
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(name)
    n, path = 2, f"{folder}/{name}"
    while True:
        try:
            return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb"), path
        except FileExistsError:
            path, n = f"{folder}/{stem} ({n}){ext}", n + 1


def copy(src, size, write):
    left = size
    while left:
        data = src.read(min(left, 1 << 20))
        if not data:
            raise Refused("The file stopped halfway.")
        write(data)
        left -= len(data)


def read_text(src, size):
    if size > TEXT_LIMIT:
        raise Refused("That text is too long.")
    parts = []
    copy(src, size, parts.append)
    try:
        text = b"".join(parts).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused("That file isn't plain text.") from None
    return "".join(c for c in text.replace("\r\n", "\n") if c in "\n\t" or c.isprintable())


def text(src, name, size, folder):
    words = read_text(src, size)
    f, path = new_file(folder, safe_name(name))
    with f:
        f.write(words.encode())
    return path


def pixels(src, size):
    """A picture's (width, height, RGBA pixels), from the service, which opens it in a box of its own."""
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(SOCKET)
        s.sendall(json.dumps({"do": "picture", "size": size}).encode() + b"\n")
        f = s.makefile("rb")
        try:
            copy(src, size, s.sendall)
            s.shutdown(socket.SHUT_WR)
        except (BrokenPipeError, ConnectionResetError):
            pass  # it says why below
        while line := f.readline(1 << 16):
            answer = json.loads(line)
            if "error" in answer:
                raise Refused(answer["error"])
            if "picture" in answer:
                w, h = answer["picture"]
                if not (type(w) is type(h) is int and 1 <= w <= PICTURE_SIDE and 1 <= h <= PICTURE_SIDE):
                    raise Refused("That picture is too big.")
                data = f.read(w * h * 4)
                if len(data) != w * h * 4:
                    raise Refused("The picture stopped halfway. Try again.")
                return w, h, data
    raise Refused("The boxes service stopped in the middle of this. Please try again.")


def picture(src, name, size, folder):
    from PyQt6.QtGui import QImage
    w, h, data = pixels(src, size)
    image = QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    f, path = new_file(folder, safe_name(name, ".png"))
    f.close()
    if not image.save(path, "PNG"):
        os.unlink(path)
        raise Refused("The picture couldn't be saved. Is the disk full?")
    return path


def other(src, name, size, folder):
    os.makedirs(folder, exist_ok=True)
    if size > min(OTHER_LIMIT, shutil.disk_usage(folder).free - (1 << 30)):
        raise Refused("That file is too big.")
    f, path = new_file(folder, safe_name(name, "") + ".zip")
    try:
        with f, zipfile.ZipFile(f, "w", zipfile.ZIP_STORED) as z, \
                z.open(zipfile.ZipInfo(safe_name(name)), "w", force_zip64=True) as inside:
            copy(src, size, inside.write)
    except BaseException:
        os.unlink(path)
        raise
    return path


def wallpaper(path):
    try:
        r = subprocess.run(["plasma-apply-wallpaperimage", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=30, check=False)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
