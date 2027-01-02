#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Brings what doesn't come from Debian up to date in a box (root): MC-Browser, and programming languages the
user installed by hand. The agent runs it after Debian's own updates.

    update.py [--new]    --new: also when MC-Browser isn't installed (while the image is made)
"""
import os
import re
import subprocess
import sys
import tempfile
import urllib.request

RELEASES = "https://github.com/Kinggregv2/MC-Browser/releases"
LANGUAGES = "/usr/lib/mcos-box/mcos-update-languages"
ENV = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}


def installed():
    r = subprocess.run(["dpkg-query", "-W", "-f", "${Version}", "mcbrowser"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, text=True)
    return r.stdout


def newest():
    tag = os.environ.get("MCBROWSER")
    if not tag:
        with urllib.request.urlopen(f"{RELEASES}/latest", timeout=60) as r:  # it leads to the newest one's page
            tag = r.url.rsplit("/", 1)[-1]
    if not re.fullmatch(r"v[0-9][0-9A-Za-z.+~-]{0,40}", tag):
        raise RuntimeError("no release of MC-Browser found")
    return tag[1:]


def download(version, path):
    url = f"{RELEASES}/download/v{version}/mcbrowser_{version}_amd64.deb"
    with urllib.request.urlopen(url, timeout=60) as r, open(path, "wb") as f:
        while data := r.read(1 << 20):
            f.write(data)


def browser(new=False):
    have = installed()
    if not have and not new:
        return  # the user removed it
    version = newest()
    if have and subprocess.run(["dpkg", "--compare-versions", version, "gt", have]).returncode:
        return
    with tempfile.TemporaryDirectory() as folder:
        os.chmod(folder, 0o755)
        download(version, f"{folder}/mcbrowser.deb")
        subprocess.run(["apt-get", "-y", "-q", "-oDPkg::Lock::Timeout=300", "install", f"{folder}/mcbrowser.deb"],
                       env=ENV, check=True, stdin=subprocess.DEVNULL)


def main():
    if sys.argv[1:2] == ["download"]:
        return download(newest(), sys.argv[2])
    browser("--new" in sys.argv)
    if os.path.exists(LANGUAGES):
        subprocess.run(["runuser", "-l", "user", "-c", f"/usr/bin/python3 {LANGUAGES} update"], timeout=3600)
    return None


if __name__ == "__main__":
    main()
