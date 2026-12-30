#!/usr/bin/python3
"""Files as the VPN companies make them (with made-up keys), and broken or hostile ones."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../host"))
from vpnfile import BadFile, parse

K, P, S = "A" * 42 + "A=", "B" * 42 + "E=", "C" * 42 + "I="
surfshark = f"[Interface]\nAddress = 10.14.0.2/16\nPrivateKey = {K}\nDNS = 162.252.172.57, 149.154.159.92\n[Peer]\n" \
            f"PublicKey = {P}\nAllowedIPs = 0.0.0.0/0\nEndpoint = us-dtw.prod.surfshark.com:51820\n"
proton = f"[Interface]\n# Key for test\n# NetShield = 1\nPrivateKey = {K}\nAddress = 10.2.0.2/32, 2a07:b944::2:2/128\n" \
         f"DNS = 10.2.0.1, 2a07:b944::2:1\n\n[Peer]\n# NL-FREE#1\nPublicKey = {P}\nAllowedIPs = 0.0.0.0/0, ::/0\n" \
         "Endpoint = 192.0.2.7:51820\nPersistentKeepalive = 25\n"
nord = f"[Interface]\r\nPrivateKey={K}\r\nAddress=10.5.0.2/32\r\nDNS=103.86.96.100\r\n[Peer]\r\nPublicKey={P}\r\n" \
       "AllowedIPs=0.0.0.0/0,::/0\r\nEndpoint=es232.nordvpn.com:51820\r\n"
ivpn = f"[Interface]\nPrivateKey = {K}\nAddress = fd00:4956:504e:ffff::ac1a:704b/128\nAddress = 172.26.112.75/32\n" \
       f"DNS = 172.16.0.1\n[Peer]\nPresharedKey = {S}\nPublicKey = {P}\nAllowedIPs = 0.0.0.0/0\n" \
       "Endpoint = [2001:db8::5]:2049\n"
a = parse(surfshark)
assert (a["address"], a["dns"], a["host"], a["port"], a["key"], a["peer"]) == (
    "10.14.0.2", "162.252.172.57", "us-dtw.prod.surfshark.com", 51820, K, P)
assert parse(proton)["address"] == "10.2.0.2" and parse(proton)["dns"] == "10.2.0.1"
assert parse(nord)["host"] == "es232.nordvpn.com"
a = parse(ivpn)
assert (a["address"], a["host"], a["port"], a["shared"]) == ("172.26.112.75", "2001:db8::5", 2049, S)
assert parse(surfshark.replace(K, "<insert_your_private_key_here>"), f" {S} ")["key"] == S
assert parse(surfshark.replace("[Peer]", "PostUp = rm -rf /\nMTU = 99999\n[Peer]"))["mtu"] == 1380
assert "rm" not in str(parse(surfshark.replace("[Peer]", "PostUp = rm -rf /\n[Peer]")))
for bad in ("", "hello", "client\nremote x 1194\n<ca>\n", surfshark.replace(K, "short"), surfshark.replace(P, ""),
            surfshark.replace("us-dtw.prod.surfshark.com", "$(reboot)"), surfshark.replace("51820", "0"),
            surfshark.replace("51820", "١٢"), surfshark.replace("us-dtw.prod.surfshark.com", "-x"),
            surfshark.replace("10.14.0.2/16", "fd00::1/128"), surfshark + f"[Peer]\nPublicKey = {P}\n",
            surfshark.replace("[Peer]", "Jc = 4\n[Peer]"), surfshark + "#" * 70000, None):
    try:
        parse(bad)
    except BadFile:
        continue
    raise SystemExit(f"taken over: {str(bad)[:200]}")
print("PASS  VPN files")
