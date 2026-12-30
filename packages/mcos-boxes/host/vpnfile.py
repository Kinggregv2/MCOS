# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads the WireGuard file (.conf) that VPN companies give out. Only the values a bridge needs are
taken over, each one checked; commands in such a file (PostUp and the like) are never looked at."""
import ipaddress
import re

LIMIT = 64 << 10
KEY = re.compile(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=")
HOST = re.compile(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62}\.)*[A-Za-z0-9-]{0,62}[A-Za-z0-9]")
FALLBACK_DNS = "9.9.9.9"  # asked through the VPN too

COMPANIES = {  # name: how to get the file (checked in December 2026)
    "Surfshark": "In a box's browser, sign in at my.surfshark.com and open VPN > Manual setup > Router > WireGuard. Choose "
                 "\"I don't have a key pair\" and generate one, then choose a location and download its file.",
    "Proton VPN": "In a box's browser, sign in at account.protonvpn.com and open Downloads > WireGuard configuration. "
                  "Type a name, choose Linux and a server, then press Create and Download. "
                  "The file works for a year; \"Extend\" on that page adds another.",
    "NordVPN": "In a box's browser, sign in at my.nordaccount.com and open NordVPN > Advanced settings > Set up NordVPN "
               "manually. Pick a server, choose WireGuard and press Download config.",
    "IVPN": "In a box's browser, open ivpn.net/account/wireguard-config. Press Generate key, pick a server and press "
            "Download zip archive. In the box's files, right-click the zip and extract it.",
    "Another VPN": "Get a WireGuard file (.conf) from the VPN's website, with a box's browser.",
}


class BadFile(Exception):
    """Something the user should read."""


def items(text):
    return [t.strip() for t in text.split(",") if t.strip()]


def ipv4(values):
    for v in values:
        try:
            a = ipaddress.ip_interface(v).ip
        except ValueError:
            continue
        if a.version == 4:
            return str(a)
    return None


def parse(text, key=""):
    """{"key", "address", "dns", "peer", "shared", "host", "port", "mtu"}"""
    if not isinstance(text, str) or len(text) > LIMIT:
        raise BadFile("That isn't a WireGuard file.")
    if re.search(r"^\s*(client|remote\s+\S+\s+\d+|<ca>)\s*$", text, re.M):
        raise BadFile("This is an OpenVPN file. Choose WireGuard on the VPN's website and download that one.")
    parts, now = {"interface": [], "peer": []}, None
    for line in text.lstrip("\ufeff").splitlines():
        line = line.split("#", 1)[0].strip()
        if m := re.fullmatch(r"\[(\w+)\]", line):
            now = parts.get(m[1].lower())
            if now is not None:
                now.append({})
        elif "=" in line and now:
            k, v = line.split("=", 1)
            k = k.strip().lower()
            now[-1][k] = f"{now[-1][k]},{v.strip()}" if k in ("address", "dns") and k in now[-1] else v.strip()
    if len(parts["interface"]) != 1 or not parts["peer"]:
        raise BadFile("That isn't a WireGuard file. It has a part [Interface] and a part [Peer].")
    if len(parts["peer"]) > 1:
        raise BadFile("This file has more than one server. Download one with a single server.")
    mine, peer = parts["interface"][0], parts["peer"][0]
    if any(k in mine for k in ("jc", "jmin", "jmax", "h1")):
        raise BadFile("This file is for AmneziaWG. Choose plain WireGuard on the VPN's website.")
    key = (key or "").strip() or mine.get("privatekey", "")
    if not KEY.fullmatch(key):
        raise BadFile("The private key isn't in this file. The VPN's website shows it once, when the key is made: "
                      "put it in \"Private key\", or make a new key there and download the file again.")
    if not KEY.fullmatch(peer.get("publickey", "")):
        raise BadFile("The server's public key is missing in this file. Download it again.")
    shared = peer.get("presharedkey", "")
    if shared and not KEY.fullmatch(shared):
        raise BadFile("The preshared key in this file is damaged. Download it again.")
    address = ipv4(items(mine.get("address", "")))
    if not address:
        raise BadFile("This file has no IPv4 address. Choose IPv4 on the VPN's website.")
    host, _, port = peer.get("endpoint", "").rpartition(":")
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
        try:
            good = ipaddress.ip_address(host).version == 6 and "%" not in host
        except ValueError:
            good = False
    else:
        good = HOST.fullmatch(host)
    if not good or not re.fullmatch(r"\d{1,5}", port, re.A) or not 1 <= int(port) <= 65535:
        raise BadFile("The server's address is missing in this file. Download it again.")
    mtu = mine.get("mtu", "")
    mtu = int(mtu) if re.fullmatch(r"\d{4}", mtu, re.A) and 1280 <= int(mtu) <= 1440 else 1380
    return {"key": key, "address": address, "dns": ipv4(items(mine.get("dns", ""))) or FALLBACK_DNS,
            "peer": peer["publickey"], "shared": shared, "host": host, "port": int(port), "mtu": mtu}
