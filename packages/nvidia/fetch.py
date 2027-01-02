#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads CachyOS's NVIDIA driver packages, checks their signatures and unpacks them.

Usage: fetch.py versions FAMILY           print what CachyOS has now ("name version" lines)
       fetch.py get FAMILY DIR            download and unpack it: DIR/NAME/…, DIR/versions
FAMILY is nvidia (GTX 16, RTX 20 and newer) or nvidia-580 (GTX 750 to GTX 10, Titan V).
Exit code 3: CachyOS is in the middle of an update (the parts' versions differ), try later.

Packages CachyOS takes unchanged from Arch Linux come from Arch. NVIDIA_REPOS=arch takes
everything from there, to try this where CachyOS's server can't be reached."""
import base64
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPOS = {
    "cachyos": (["https://mirror.cachyos.org/repo/x86_64/cachyos", "https://cdn77.cachyos.org/repo/x86_64/cachyos"], "cachyos"),
    "extra": (["https://geo.mirror.pkgbuild.com/extra/os/x86_64"], "arch"),
    "multilib": (["https://geo.mirror.pkgbuild.com/multilib/os/x86_64"], "arch"),
}
if os.environ.get("NVIDIA_REPOS") == "arch":
    del REPOS["cachyos"]
EGL = ["egl-wayland", "egl-wayland2", "egl-gbm", "egl-x11"]
# (the driver's own parts, which must be the same version; what goes with them)
FAMILIES = {
    "nvidia": (["nvidia-utils", "opencl-nvidia", "nvidia-open-dkms", "lib32-nvidia-utils", "lib32-opencl-nvidia"],
               ["nvidia-settings"] + EGL),
    "nvidia-580": (["nvidia-580xx-utils", "opencl-nvidia-580xx", "nvidia-580xx-dkms", "lib32-nvidia-580xx-utils",
                    "lib32-opencl-nvidia-580xx"], EGL),
}


def download(urls, name):
    """The file's content, from the first server that has it."""
    for attempt in range(3):
        for url in urls:
            try:
                with urllib.request.urlopen(f"{url}/{urllib.parse.quote(name)}", timeout=120) as r:
                    return r.read()
            except OSError as e:
                error = f"{url}/{name}: {e}"
        time.sleep(5 * (attempt + 1))
    sys.exit(f"can't download {error}")


def untar(data):
    """A tar file, whatever it's compressed with."""
    if data[:4] == b"\x28\xb5\x2f\xfd":
        data = subprocess.run(["zstd", "-dc"], input=data, stdout=subprocess.PIPE, check=True).stdout
    return tarfile.open(fileobj=io.BytesIO(data))


def packages():
    """{name: {repo, FILENAME, VERSION, SHA256SUM}}; CachyOS's own packages go before Arch's."""
    found = {}
    for repo, (urls, _keys) in REPOS.items():
        with untar(download(urls, repo + ".db")) as db:
            for member in db:
                if not member.name.endswith("/desc"):
                    continue
                fields = {}
                for block in db.extractfile(member).read().decode().split("\n\n"):
                    key, _, value = block.strip().partition("\n")
                    fields[key.strip("%")] = value
                found.setdefault(fields["NAME"], dict(fields, repo=repo))
    return found


def choose(family):
    have = packages()
    same, others = FAMILIES[family]
    missing = [n for n in same + others if n not in have]
    if missing:
        sys.exit(f"not in the package lists any more: {', '.join(missing)}")
    versions = {have[n]["VERSION"].rsplit("-", 1)[0] for n in same}
    if len(versions) != 1:
        print(f"{family}: an update is on its way ({', '.join(sorted(versions))})", file=sys.stderr)
        sys.exit(3)
    return [have[n] for n in same + others]


def arch_keys(tmp):
    """Arch's newest keys: the keyring package, if Debian's copy of the keys vouches for it."""
    old = "/usr/share/keyrings/archlinux.gpg"  # Debian's package archlinux-keyring
    urls = ["https://geo.mirror.pkgbuild.com/core/os/x86_64"]
    with untar(download(urls, "core.db")) as db:
        name = next(m.name for m in db if m.name.startswith("archlinux-keyring-") and m.name.endswith("/desc"))
        name = db.extractfile(name).read().decode().split("%FILENAME%\n")[1].split("\n")[0]
    data = download(urls, name)
    check(data, download(urls, name + ".sig"), old, name, tmp)
    path = os.path.join(tmp, "arch.gpg")
    with untar(data) as tar, open(path, "wb") as f:
        f.write(tar.extractfile("usr/share/pacman/keyrings/archlinux.gpg").read())
    return path


def binary(keys):
    """Keys as gpgv reads them: key files are text or binary."""
    blocks = re.findall(rb"-----BEGIN PGP PUBLIC KEY BLOCK-----(.*?)-----END", keys, re.S)
    if not blocks:
        return keys
    # (after the headers' empty line; the last line starting with = is a checksum)
    return b"".join(base64.b64decode(re.sub(rb"\n=[^\n]*\s*$", b"", b.replace(b"\r", b"").split(b"\n\n", 1)[1]))
                    for b in blocks)


def check(data, signature, keys, name, tmp):
    with open(os.path.join(tmp, "keys"), "wb") as f, open(keys, "rb") as k:
        f.write(binary(k.read()))
    with open(os.path.join(tmp, "data"), "wb") as f:
        f.write(data)
    with open(os.path.join(tmp, "sig"), "wb") as f:
        f.write(signature)
    r = subprocess.run(["gpgv", "--keyring", os.path.join(tmp, "keys"), os.path.join(tmp, "sig"), os.path.join(tmp, "data")],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        sys.exit(f"{name}: the signature is wrong\n{r.stdout}")
    print(f"{name}: signature is good", file=sys.stderr)


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("versions", "get") or sys.argv[2] not in FAMILIES:
        sys.exit(__doc__)
    chosen = choose(sys.argv[2])
    versions = "".join(f"{p['NAME']} {p['VERSION']} {p['repo']}\n" for p in chosen)
    if sys.argv[1] == "versions":
        print(versions, end="")
        return
    out = sys.argv[3]
    with tempfile.TemporaryDirectory() as tmp:
        keys = {"cachyos": os.path.join(HERE, "cachyos.gpg"), "arch": arch_keys(tmp)}
        for p in chosen:
            urls, key = REPOS[p["repo"]]
            data = download(urls, p["FILENAME"])
            if hashlib.sha256(data).hexdigest() != p["SHA256SUM"]:
                sys.exit(f"{p['FILENAME']}: damaged download")
            check(data, download(urls, p["FILENAME"] + ".sig"), keys[key], p["FILENAME"], tmp)
            where = os.path.join(out, p["NAME"])
            os.makedirs(where)
            subprocess.run(["tar", "--zstd", "-x", "--no-same-owner", "-p", "-C", where], input=data, check=True)
    with open(os.path.join(out, "versions"), "w") as f:
        f.write(versions)


main()
