# SPDX-License-Identifier: GPL-3.0-or-later
"""Updates of MC-OS Boxes itself: the newest release on GitHub, as Debian packages. The connection to GitHub is
encrypted and checked here, so the internet box that carries it can't change anything in it."""
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
from urllib.parse import urljoin, urlsplit

RELEASES = "https://api.github.com/repos/Kinggregv2/MCOS/releases?per_page=40"
FILE = re.compile(r"(mcos-boxes[a-z-]*)_([0-9][0-9A-Za-z.+~]*)_amd64\.deb")


def get(url, dial, tries=5):
    """An open answer. dial(host) gives a connection to that computer's port 443."""
    for _ in range(tries):
        parts = urlsplit(url)
        if parts.scheme != "https":
            raise OSError("not an https address")
        sock = ssl.create_default_context().wrap_socket(dial(parts.hostname), server_hostname=parts.hostname)
        sock.settimeout(120)
        link = http.client.HTTPConnection(parts.hostname)
        link.sock = sock
        link.request("GET", parts.path + (f"?{parts.query}" if parts.query else ""),
                     headers={"User-Agent": "mcos-boxes", "Accept": "*/*", "Connection": "close"})
        answer = link.getresponse()
        if answer.status in (301, 302, 307, 308):
            url = urljoin(url, answer.headers["Location"])
            link.close()
            continue
        if answer.status != 200:
            raise OSError(f"{parts.hostname} answered {answer.status}")
        return answer
    raise OSError("too many redirects")


def through(sock, host):
    """Asks a web proxy for a connection to host."""
    sock.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        c = sock.recv(1)  # not a byte of what comes after
        if not c or len(head) > 4096:
            raise OSError("the internet box hung up")
        head += c
    if head.split()[1:2] != [b"200"]:
        raise OSError("the internet box refused " + host)
    return sock


def version(package):
    return subprocess.run(["dpkg-query", "-W", "-f", "${Version}", package], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True).stdout


def newer(a, b):
    return not b or subprocess.run(["dpkg", "--compare-versions", a, "gt", b]).returncode == 0


def newest(releases):
    """{package: (version, asset)} of the newest finished release."""
    for r in sorted(releases, key=lambda r: r.get("published_at") or "", reverse=True):
        if r["tag_name"].startswith("boxes-") and not r.get("draft") and not r.get("prerelease"):
            found = {m[1]: (m[2], a) for a in r["assets"] if (m := FILE.fullmatch(a["name"]))}
            if {"mcos-boxes", "mcos-boxes-image"} <= found.keys():
                return found
    return {}


def check(dial, folder):
    """Downloads what's newer than what's installed. Returns the files."""
    found = newest(json.loads(get(RELEASES, dial).read(20 << 20)))
    todo = [(p, v, a) for p, (v, a) in found.items() if newer(v, version(p))]
    shutil.rmtree(folder, ignore_errors=True)
    if not todo:
        return []
    os.makedirs(folder, 0o755)
    files = []
    for package, _, asset in todo:
        kind, _, want = (asset.get("digest") or "").partition(":")
        if kind != "sha256":
            raise OSError(f"no checksum for {asset['name']}")
        path, have = f"{folder}/{package}.deb", hashlib.sha256()
        answer = get(asset["browser_download_url"], dial)
        with open(path, "wb") as f:
            while data := answer.read(1 << 20):
                have.update(data)
                f.write(data)
        if have.hexdigest() != want:
            raise OSError(f"{asset['name']} arrived damaged")
        files.append(path)
    return files


def install(files):
    """In a unit of its own, because the service is restarted by it."""
    subprocess.run(["systemd-run", "--collect", "--quiet", "--unit=mcos-boxes-update", "--setenv=DEBIAN_FRONTEND=noninteractive",
                    "apt-get", "-y", "-q", "-oDPkg::Lock::Timeout=1800", "-oDpkg::Options::=--force-confold", "install", *files],
                   check=True)
