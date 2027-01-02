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
PAGES = "https://github.com/Kinggregv2/MCOS/releases"
FILE = re.compile(r"([a-z0-9-]+)_([0-9][0-9A-Za-z.+~-]*)_amd64\.deb")
# start of the release's name, the packages in it, those it has to have
BOXES = ("boxes-", ("mcos-boxes", "mcos-boxes-image", "mcos-boxes-sound"), {"mcos-boxes", "mcos-boxes-image"})
MAIN = ("core-debian-", ("mcos-core", "dolphin", "dolphin-data", "libdolphinvcs6"), {"mcos-core"})  # for a main system without internet


class Refused(OSError):
    def __init__(self, text, status):
        super().__init__(text)
        self.status = status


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
            raise Refused(f"{parts.hostname} answered {answer.status}", answer.status)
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
    """Without the "4:" that some of Debian's have in front: file names don't have it."""
    return re.sub(r"^\d+:", "", subprocess.run(["dpkg-query", "-W", "-f", "${Version}", package], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True).stdout)


def newer(a, b):
    return not b or subprocess.run(["dpkg", "--compare-versions", a, "gt", b]).returncode == 0


def newest(releases, which=BOXES):
    """{package: (version, asset)} of the newest finished release."""
    for r in sorted(releases, key=lambda r: r.get("published_at") or "", reverse=True):
        if r["tag_name"].startswith(which[0]) and not r.get("draft") and not r.get("prerelease"):
            found = {m[1]: (m[2], a) for a in r["assets"] if (m := FILE.fullmatch(a["name"])) and m[1] in which[1]}
            if which[2] <= found.keys():
                return found
    return {}


def releases(dial, which=BOXES):
    """Newest first, in the shape of GitHub's API."""
    try:
        return json.loads(get(RELEASES, dial).read(20 << 20))
    except Refused as e:
        if e.status not in (403, 429):
            raise
    # many others behind the same VPN or Tor address asked as well: the web pages have no such limit
    def page(url):
        return get(url, dial).read(20 << 20).decode()
    tags = list(dict.fromkeys(re.findall(rf'/releases/tag/({which[0]}[0-9][^"/?#]*)"', page(f"{PAGES}?q={which[0]}&expanded=true"))))
    found = []
    for i, tag in enumerate(tags[:3]):
        assets = []
        for row in page(f"{PAGES}/expanded_assets/{tag}").split("<li")[1:]:
            file, digest = re.search(r'href="(/[^"]+/([^"/]+\.deb))"', row), re.search(r"sha256:[0-9a-f]{64}", row)
            if file:
                assets.append({"name": file[2], "browser_download_url": urljoin(PAGES, file[1]), "digest": digest and digest[0]})
        found.append({"tag_name": tag, "published_at": str(9 - i), "assets": assets})
    return found


def check(dial, folder, which=BOXES):
    """Downloads what's newer than what's installed. Returns the files."""
    found = newest(releases(dial, which), which)
    if "dolphin-data" not in found:  # the other two only install together with it
        found = {p: f for p, f in found.items() if "dolphin" not in p}
    todo = [(p, v, a) for p, (v, a) in found.items() if newer(v, version(p)) and (version(p) or which is BOXES)]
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


def install(files, unit="mcos-boxes-update"):
    """In a unit of its own, because the service is restarted by it."""
    subprocess.run(["systemd-run", "--collect", "--quiet", f"--unit={unit}", "--setenv=DEBIAN_FRONTEND=noninteractive",
                    "apt-get", "-y", "-q", "-oDPkg::Lock::Timeout=1800", "-oDpkg::Options::=--force-confold", "install", *files],
                   check=True)
