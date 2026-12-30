# SPDX-License-Identifier: GPL-3.0-or-later
"""The internet box's bridges (runs as root in it, used by agent.py).

Every bridge of the user is a network of its own here: mbinN goes to the internet, mbtorN only
through Tor. All of them leave through this one computer, so the router sees one device.

Every Tor bridge has its own Tor. Two Tors can pick the same exit by chance, so with more than one
of them, all of Tor's exits are divided: an address belongs to one bridge only. Tor obeys such a
list strictly (ExitNodes), and connections over an exit that went to another bridge are closed
before that bridge starts.
"""
import base64
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request

STATE = "/var/lib/mcos-tor"
TORS, TOR_CONF, TOR_RUN = "/var/lib/tor-instances", "/etc/tor/instances", "/run/tor-instances"
SCOUT = "scout"         # a Tor without any box: brings the list of exits
SCOUT_PORT = 9055
EXIT_LIST = "https://check.torproject.org/exit-addresses"  # where exits really come out, measured by Tor
DAY = 24 * 3600

RULES = """
table inet mcos
delete table inet mcos
table inet mcos {
    chain input {
        type filter hook input priority 0; policy drop;
        ct state established,related accept
        iif "lo" accept
        iifname "mbin*" udp dport { 53, 67 } accept
        iifname "mbin*" tcp dport 53 accept
        iifname "mbtor*" udp dport { 67, 9053 } accept
        iifname "mbtor*" tcp dport 9040 accept
        iifname "mb*" drop
        udp dport { 68, 546 } accept
        icmpv6 type { nd-router-advert, nd-neighbor-solicit, nd-neighbor-advert } accept
    }
    chain forward {
        type filter hook forward priority 0; policy drop;
        ct state established,related accept
        oifname "mb*" drop
        iifname "mbin*" accept
    }
    chain nat_in {
        type nat hook prerouting priority -100;
        iifname "mbtor*" udp dport { 53, 9053 } redirect to :9053
        iifname "mbtor*" meta l4proto tcp redirect to :9040
    }
    chain nat_out {
        type nat hook postrouting priority 100;
        ip saddr 10.137.0.0/16 oifname != "mb*" masquerade
    }
}
"""

lock = threading.RLock()
wake = threading.Event()
now = None         # the bridges as they are
wanted = []        # numbers of the Tor bridges that boxes use


def run(*cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def must(*cmd, **kw):
    r = run(*cmd, **kw)
    if r.returncode:
        raise RuntimeError(f"{' '.join(cmd[:4])}: {r.stdout.strip()[-300:]}")


# --- networks
def start(trunk):
    """Once: the rules, which hold for every bridge that comes later too."""
    must("nft", "-f", "-", input=RULES)
    run("sysctl", "-q", "-w", "net.ipv4.ip_forward=1")
    run("modprobe", "8021q")
    run("sysctl", "-q", "-w", f"net.ipv6.conf.{trunk}.disable_ipv6=1")
    must("ip", "link", "set", trunk, "up")
    os.makedirs(STATE, 0o700, exist_ok=True)
    threading.Thread(target=keep_tors, daemon=True).start()


def apply(trunk, bridges):
    """Makes the networks match the user's bridges: [{"number": 3, "kind": "tor", "used": True}]"""
    global now, wanted
    with lock:
        if bridges == now:
            return
        names, ranges = {}, []
        for b in bridges:
            n, tor = int(b["number"]), b["kind"] == "tor"
            if not 1 <= n <= 250:
                raise RuntimeError("bad bridge number")
            net = f"10.{138 if tor else 137}.{n}"
            names[f"mb{'tor' if tor else 'in'}{n}"] = (n, net)
            ranges += [f"dhcp-range=set:b{n},{net}.10,{net}.250,255.255.255.0,12h",
                       f"dhcp-option=tag:b{n},option:router,{net}.1",
                       f"dhcp-option=tag:b{n},option:dns-server,{net}.1"]
        there = {p.split("/")[4] for p in glob.glob("/sys/class/net/mb*")}
        for name in there - names.keys():
            run("ip", "link", "del", name)
        for name in names.keys() - there:
            n, net = names[name]
            must("ip", "link", "add", "link", trunk, "name", name, "type", "vlan", "id", str(n))
            run("sysctl", "-q", "-w", f"net.ipv6.conf.{name}.disable_ipv6=1")
            must("ip", "addr", "add", f"{net}.1/24", "dev", name)
            must("ip", "link", "set", name, "up")
        os.makedirs("/etc/dnsmasq.d", exist_ok=True)
        with open("/etc/dnsmasq.d/mcos.conf", "w") as f:
            f.write("\n".join(["bind-dynamic", "interface=mbin*", "interface=mbtor*", "no-dhcp-interface=lo",
                               "dhcp-authoritative", *ranges, ""]))
        must("systemctl", "restart", "dnsmasq.service")
        tors = {int(b["number"]) for b in bridges if b["kind"] == "tor"}
        for path in glob.glob(f"{TOR_CONF}/b*"):  # a new bridge with the same number starts from nothing
            name = os.path.basename(path)
            if int(name[1:]) not in tors:
                run("systemctl", "stop", f"tor@{name}")
                shutil.rmtree(path, ignore_errors=True)
                shutil.rmtree(f"{TORS}/{name}", ignore_errors=True)
        wanted = sorted(int(b["number"]) for b in bridges if b["kind"] == "tor" and b["used"])
        now = bridges
        wake.set()


# --- dividing Tor's exits
def exits(consensus):
    """{fingerprint: address} of the exits that can be used now, from Tor's own list."""
    out, relay = {}, None
    for line in consensus.splitlines():
        if line.startswith("r "):
            bits = line.split()
            address = next((b for b in bits[4:] if re.fullmatch(r"\d+(\.\d+){3}", b)), None)
            relay = address and (base64.b64decode(bits[2] + "=").hex().upper(), address)
        elif line.startswith("s ") and relay:
            flags = set(line.split()[1:])
            if {"Exit", "Running", "Valid"} <= flags and "BadExit" not in flags:
                out[relay[0]] = relay[1]
            relay = None
    return out


def measured(text):
    """{fingerprint: {addresses}} from Tor's list of where exits really come out."""
    out, relay = {}, None
    for line in text.splitlines():
        if m := re.fullmatch(r"ExitNode ([0-9A-F]{40})", line.strip()):
            relay = m[1]
        elif relay and (m := re.match(r"ExitAddress (\d+(?:\.\d+){3}) ", line)):
            out.setdefault(relay, set()).add(m[1])
    return out


def divide(relays, seen, bridges, secret):
    """{bridge: [fingerprints]}. Exits that share an address, or a neighbourhood of 256 addresses,
    always stay together. A new bridge only takes exits from the others, it doesn't shuffle theirs."""
    parent = {}

    def top(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for relay, address in relays.items():
        for a in {address} | seen.get(relay, set()):
            parent[top(a.rsplit(".", 1)[0])] = top(address.rsplit(".", 1)[0])
    groups = {}
    for relay, address in relays.items():
        groups.setdefault(top(address.rsplit(".", 1)[0]), []).append(relay)
    out = {b: [] for b in bridges}
    for members in groups.values():
        name = min(relays[m] for m in members)
        owner = max(bridges, key=lambda b: hashlib.sha256(f"{secret} {b} {name}".encode()).digest())
        out[owner] += members
    return {b: sorted(m) for b, m in out.items()}


# --- the Tors
class Control:
    """One of the Tors' control sockets."""
    def __init__(self, name):
        self.s = socket.socket(socket.AF_UNIX)
        try:
            self.s.settimeout(20)
            self.s.connect(f"{TOR_RUN}/{name}/control")
            self.f = self.s.makefile("rb")
            with open(f"{TOR_RUN}/{name}/control.authcookie", "rb") as c:
                self.ask(f"AUTHENTICATE {c.read().hex()}")
        except BaseException:
            self.s.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.s.close()

    def ask(self, line):
        self.s.sendall(line.encode() + b"\r\n")
        out = []
        while True:
            answer = self.f.readline().decode("utf-8", "replace").rstrip("\r\n")
            if not answer.startswith("250"):
                raise RuntimeError(f"tor: {answer[:200]}")
            out.append(answer[4:])
            if answer[3] == "+":
                while (more := self.f.readline().decode("utf-8", "replace").rstrip("\r\n")) != ".":
                    if not more:
                        raise RuntimeError("tor stopped answering")
                    out.append(more)
            elif answer[3] == " ":
                return out


def ready(number):
    """Can boxes on this Tor bridge reach the internet yet?"""
    try:
        with Control(f"b{number}") as c:
            return "status/circuit-established=1" in c.ask("GETINFO status/circuit-established")
    except (OSError, RuntimeError):
        return False


def active(name):
    return run("systemctl", "is-active", "-q", f"tor@{name}").returncode == 0


def write_conf(name, lines):
    if not os.path.isdir(f"{TOR_CONF}/{name}") or not os.path.isdir(f"{TORS}/{name}"):
        must("tor-instance-create", name)
        if name != SCOUT:  # what's public anyway needn't be downloaded by each of them
            for path in glob.glob(f"{TORS}/{SCOUT}/cached-*"):
                try:
                    copy = shutil.copy(path, f"{TORS}/{name}/")
                    shutil.chown(copy, f"_tor-{name}", f"_tor-{name}")
                except OSError:
                    pass
    path = f"{TOR_CONF}/{name}/torrc"
    with open(path + ".new", "w") as f:
        f.write("\n".join(["SocksPort 0", "ClientOnly 1", "DormantCanceledByStartup 1", *lines, ""]))
    os.replace(path + ".new", path)


def use(number, share):
    """Starts a bridge's Tor with its share of the exits (None: all), or changes the share."""
    name, net = f"b{number}", f"10.138.{number}.1"
    # NoIsolateClientAddr: boxes on one bridge look the same from outside. NoIPv6Traffic: the exits are divided by IPv4
    write_conf(name, [f"TransPort {net}:9040 NoIsolateClientAddr NoIPv6Traffic", f"DNSPort {net}:9053 NoIsolateClientAddr",
                      "AutomapHostsOnResolve 1", "VirtualAddrNetworkIPv4 10.192.0.0/10", "ClientUseIPv6 0",
                      *([f"ExitNodes {','.join(share)}"] if share else [])])
    if not active(name):
        must("systemctl", "restart", "--no-block", f"tor@{name}")
        return
    try:
        with Control(name) as c:
            if not share:
                c.ask("RESETCONF ExitNodes")
                return
            c.ask(f'SETCONF ExitNodes="{",".join(share)}"')
            mine = set(share)
            for line in c.ask("GETINFO circuit-status"):
                m = re.match(r"(?:circuit-status=)?(\d+) \w+ (\S+) .*PURPOSE=(GENERAL|CONFLUX\w*)", line)
                last = m and re.match(r"\$([0-9A-F]{40})", m[2].split(",")[-1])
                if last and last[1] not in mine:
                    try:
                        c.ask(f"CLOSECIRCUIT {m[1]}")
                    except RuntimeError:
                        pass  # it was closed already
    except (OSError, RuntimeError) as e:  # still starting: it reads the new list from its file
        print("tor:", e, file=sys.stderr)
        must("systemctl", "restart", "--no-block", f"tor@{name}")


def load(name, other):
    try:
        with open(f"{STATE}/{name}") as f:
            return json.load(f)
    except (OSError, ValueError):
        return other


def keep(name, what):
    with open(f"{STATE}/{name}.new", "w") as f:
        json.dump(what, f)
    os.replace(f"{STATE}/{name}.new", f"{STATE}/{name}")


def real_addresses():
    """Tor's own measurements, downloaded through Tor. {} while they can't be had."""
    old = load("measured", {"at": 0, "text": ""})
    if not 0 <= time.time() - old["at"] < DAY:
        try:
            proxy = urllib.request.ProxyHandler({"https": f"http://127.0.0.1:{SCOUT_PORT}"})
            with urllib.request.build_opener(proxy).open(EXIT_LIST, timeout=60) as r:
                text = r.read(32 << 20).decode("ascii", "replace")
            if len(measured(text)) > 100:
                old = {"at": time.time(), "text": text}
                keep("measured", old)
        except (OSError, ValueError) as e:
            print("exit list:", e, file=sys.stderr)
    return measured(old["text"])


def shares(bridges):
    """Which exits every bridge may use, or None when Tor's list isn't there yet."""
    saved = load("shares", {"at": 0, "for": {}})
    have = {int(k): v for k, v in saved["for"].items()}
    if all(have.get(b) for b in bridges) and 0 <= time.time() - saved["at"] < DAY:
        return {b: have[b] for b in bridges}
    write_conf(SCOUT, [f"HTTPTunnelPort 127.0.0.1:{SCOUT_PORT}"])
    if not active(SCOUT):
        must("systemctl", "start", "--no-block", f"tor@{SCOUT}")
    try:
        with Control(SCOUT) as c:
            if "status/circuit-established=1" not in c.ask("GETINFO status/circuit-established"):
                return None
        with open(f"{TORS}/{SCOUT}/cached-microdesc-consensus", encoding="ascii", errors="replace") as f:
            relays = exits(f.read())
    except (OSError, RuntimeError):
        return None
    if len(relays) < 200:
        return None
    if not os.path.exists(f"{STATE}/secret"):
        keep("secret", os.urandom(32).hex())
    out = divide(relays, real_addresses(), bridges, load("secret", ""))
    if not all(out.values()):
        return None
    keep("shares", {"at": time.time(), "for": out})
    return out


def keep_tors():
    running, wait = {}, 3600
    while True:
        wake.wait(wait)
        wake.clear()
        with lock:
            bridges = list(wanted)
        try:
            for path in glob.glob(f"{TOR_CONF}/b*"):
                number = int(os.path.basename(path)[1:])
                if number not in bridges:
                    running.pop(number, None)
                    if active(f"b{number}"):
                        run("systemctl", "stop", f"tor@b{number}")
            # one Tor bridge needs no list of its own
            plan = shares(bridges) if len(bridges) > 1 else {b: None for b in bridges}
            if plan is None:  # the ones that already run go on, new ones wait
                wait = 2
                continue
            with lock:
                if bridges != wanted:
                    wake.set()
                    continue
            # first the ones that give exits away, then the new ones that get them
            for b in sorted(bridges, key=lambda b: b not in running):
                if b not in running or running[b] != plan[b] or not active(f"b{b}"):
                    use(b, plan[b])
                    running[b] = plan[b]
            if active(SCOUT):
                run("systemctl", "stop", f"tor@{SCOUT}")
            wait = 3600
        except Exception as e:  # noqa: BLE001 - try again, boxes on Tor have no internet until it works
            print("tor bridges:", repr(e), file=sys.stderr)
            wait = 20
