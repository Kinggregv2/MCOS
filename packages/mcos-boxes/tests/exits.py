#!/usr/bin/python3
"""Checks how Tor's exits are divided between Tor bridges, with a made-up list."""
import base64
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "guest"))
from bridges import divide, exits, measured  # noqa: E402

random.seed(4)
text, seen, ids = [], [], []
for i in range(2500):
    ident = random.randbytes(20)
    ip = f"{random.randrange(1, 60)}.{random.randrange(4)}.{random.randrange(3)}.{random.randrange(1, 255)}"
    flags = "Exit Fast Running Valid" if i % 5 else random.choice(["Fast Running Valid", "BadExit Exit Running Valid"])
    text += [f"r relay{i} {base64.b64encode(ident).decode().rstrip('=')} 2038-01-01 00:00:00 {ip} 9001 0", f"s {flags}"]
    ids.append((ident.hex().upper(), ip, bool(i % 5)))
    if i % 40 == 1:  # comes out somewhere else than where it's listed
        seen += [f"ExitNode {ident.hex().upper()}", "Published 2026-12-30 01:00:00",
                 f"ExitAddress {random.randrange(1, 60)}.0.0.9 2026-12-30 02:00:00"]
relays, real = exits("\n".join(text)), measured("\n".join(seen))
assert relays == {f: ip for f, ip, good in ids if good}, "only usable exits, all of them"
assert len(real) == len([1 for i in range(2500) if i % 40 == 1])
before = divide(relays, real, [2, 3, 5], "x")
after = divide(relays, real, [2, 3, 5, 6], "x")
for share in (before, after):
    owner = {}
    for bridge, members in share.items():
        assert len(members) > 50, "enough exits for everyone"
        for m in members:
            for address in {relays[m]} | real.get(m, set()):
                assert owner.setdefault(address, bridge) == bridge, f"{address} is on two bridges"
    assert sum(map(len, share.values())) == len(relays)
assert all(set(after[b]) <= set(before[b]) for b in before), "a new bridge doesn't shuffle the others"
print("exits are divided:", {b: len(m) for b, m in after.items()})
