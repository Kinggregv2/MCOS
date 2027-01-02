#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Brings what doesn't come from Debian up to date in a box (root): MC-Browser, and programming languages the
user installed by hand. The agent runs it after Debian's own updates.

    update.py [--new]    --new: also when MC-Browser isn't installed (while the image is made)
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

REPO = "Kinggregv2/MC-Browser"
FILE = re.compile(r"/mcbrowser_([0-9][0-9A-Za-z.+~-]*)_amd64\.deb$")
LANGUAGES = "/usr/lib/mcos-box/mcos-update-languages"
ENV = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}


def installed():
    r = subprocess.run(["dpkg-query", "-W", "-f", "${Version}", "mcbrowser"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, text=True)
    return r.stdout


def page(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mcos-boxes"}), timeout=60) as r:
        return r.read(20 << 20).decode()


def newest():
    """(version, address) of the newest package for this computer."""
    if url := os.environ.get("MCBROWSER"):
        return FILE.search(url)[1], url
    try:
        releases = json.loads(page(f"https://api.github.com/repos/{REPO}/releases?per_page=10"))
        urls = [a["browser_download_url"] for r in releases if not r["draft"] and not r["prerelease"] for a in r["assets"]]
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):
            raise
        # many others behind the same Tor or VPN address asked as well: the web page has no limit
        tags = re.findall(r'/releases/tag/([^"/?#]+)"', page(f"https://github.com/{REPO}/releases"))
        urls = ["https://github.com" + u for tag in dict.fromkeys(tags) for u in re.findall(
            r'href="(/[^"]+\.deb)"', page(f"https://github.com/{REPO}/releases/expanded_assets/{tag}"))]
    for url in urls:
        if m := FILE.search(url):
            return m[1], url
    raise RuntimeError("no release of MC-Browser found")


def download(url, path):
    with urllib.request.urlopen(url, timeout=60) as r, open(path, "wb") as f:
        while data := r.read(1 << 20):
            f.write(data)


def browser(new=False):
    have = installed()
    if not have and not new:
        return  # the user removed it
    version, url = newest()
    if have and subprocess.run(["dpkg", "--compare-versions", version, "gt", have]).returncode:
        return
    with tempfile.TemporaryDirectory() as folder:
        os.chmod(folder, 0o755)
        download(url, f"{folder}/mcbrowser.deb")
        subprocess.run(["apt-get", "-y", "-q", "-oDPkg::Lock::Timeout=300", "install", f"{folder}/mcbrowser.deb"],
                       env=ENV, check=True, stdin=subprocess.DEVNULL)


def main():
    if sys.argv[1:2] == ["download"]:
        return download(newest()[1], sys.argv[2])
    browser("--new" in sys.argv)
    if os.path.exists(LANGUAGES):
        subprocess.run(["runuser", "-l", "user", "-c", f"/usr/bin/python3 {LANGUAGES} update"], timeout=3600)
    return None


if __name__ == "__main__":
    main()
