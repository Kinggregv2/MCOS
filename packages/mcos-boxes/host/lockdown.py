# SPDX-License-Identifier: GPL-3.0-or-later
"""Takes the internet away from the main system.

The network cards (wired and Wi-Fi) go to the internet box as whole devices, so the main
system never even runs their drivers. That needs the computer's IOMMU (VT-d or AMD-Vi); without
it a wired card can still be used by passing its raw traffic on, while the main system has no
address on it. A firewall refuses everything else either way."""
import glob
import os
import shutil
import subprocess

FLAG = "/etc/mcos-boxes/no-internet"
APT = "/etc/apt/apt.conf.d/50mcos-boxes"
GRUB = "/etc/default/grub.d/50-mcos-boxes.cfg"
NETWORKING = ["NetworkManager.service", "NetworkManager-wait-online.service", "wpa_supplicant.service",
              "systemd-networkd.service", "systemd-networkd.socket", "networking.service", "iwd.service",
              "systemd-resolved.service", "systemd-timesyncd.service", "avahi-daemon.service", "avahi-daemon.socket",
              "ModemManager.service"]
FIREWALL = """
table inet mcos_boxes
delete table inet mcos_boxes
table inet mcos_boxes {
    chain input { type filter hook input priority -300; policy drop; iif "lo" accept; }
    chain forward { type filter hook forward priority -300; policy drop; }
    chain output {
        type filter hook output priority -300; policy drop;
        oif "lo" tcp dport 3142 meta skuid != { %s } drop
        oif "lo" accept
    }
}
"""


def run(*cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def enabled():
    return os.path.exists(FLAG)


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def no_ipv6(name):
    path = f"/proc/sys/net/ipv6/conf/{name}/disable_ipv6"
    if os.path.exists(path):  # some computers have IPv6 turned off altogether
        write(path, "1")


def firewall():
    import pwd
    users = ["0"]
    try:
        users.append(str(pwd.getpwnam("_apt").pw_uid))
    except KeyError:
        pass
    r = run("nft", "-f", "-", input=FIREWALL % ", ".join(users))
    if r.returncode:
        raise RuntimeError("The firewall didn't start: " + r.stdout)


def cards():
    """(PCI address, can be given away) of every network card."""
    out = []
    for dev in sorted(glob.glob("/sys/bus/pci/devices/*")):
        if not read(f"{dev}/class").startswith("0x02"):
            continue
        group = f"{dev}/iommu_group/devices"
        own = os.path.isdir(group) and all(
            read(f"{group}/{d}/class")[:4] in ("0x02", "0x06") for d in os.listdir(group))
        out.append((os.path.basename(dev), own))
    return out


def names(address):
    path = f"/sys/bus/pci/devices/{address}"
    return [os.path.basename(p) for p in glob.glob(f"{path}/net/*") + glob.glob(f"{path}/virtio*/net/*")]


def problem():
    """What the user has to know about their computer, if anything."""
    if not enabled():
        return None
    stuck = [a for a, own in cards() if not own]
    if any(read(f"/sys/bus/pci/devices/{a}/class").startswith("0x0280") for a in stuck):
        return ("Wi-Fi can't be used yet: this computer can't give its Wi-Fi card to the internet box. Turn on "
                "VT-d (Intel) or IOMMU (AMD) in the BIOS settings. A network cable works.")
    return None


def bridge_for(name):
    bridge = f"br-w{name}"[:15]
    if not os.path.isdir(f"/sys/class/net/{bridge}"):
        run("ip", "link", "add", bridge, "type", "bridge", "stp_state", "0", check=True)
    for n in (bridge, name):
        no_ipv6(n)
    run("ip", "addr", "flush", "dev", name)
    run("ip", "link", "set", name, "master", bridge, "up", check=True)
    run("ip", "link", "set", bridge, "up", check=True)
    return bridge


def take_cards(user):
    """Gets every network card ready for the internet box: (whole devices, wired ones to pass on)."""
    given, wired = [], []
    run("modprobe", "vfio-pci")
    for address, own in cards():
        dev = f"/sys/bus/pci/devices/{address}"
        if own:
            try:
                for d in os.listdir(f"{dev}/iommu_group/devices"):
                    node = f"/sys/bus/pci/devices/{d}"
                    if read(f"{node}/class").startswith("0x06"):
                        continue
                    if os.path.basename(os.path.realpath(f"{node}/driver")) == "vfio-pci":
                        continue
                    write(f"{node}/driver_override", "vfio-pci")
                    if os.path.exists(f"{node}/driver"):
                        write(f"{node}/driver/unbind", d)
                    write("/sys/bus/pci/drivers_probe", d)
                group = os.path.basename(os.path.realpath(f"{dev}/iommu_group"))
                shutil.chown(f"/dev/vfio/{group}", user)
                given.append(address)
                continue
            except OSError as e:
                print(f"{address}: can't be given to the internet box: {e}")
        if read(f"{dev}/class").startswith("0x0200"):
            wired += names(address)
    # USB network adapters: their traffic is passed on too, when they're wired ones
    for path in glob.glob("/sys/class/net/*"):
        if "/usb" in os.path.realpath(path) and not os.path.isdir(f"{path}/wireless"):
            wired.append(os.path.basename(path))
    return given, wired


def turn_on():
    os.makedirs(os.path.dirname(FLAG), exist_ok=True)
    os.makedirs(os.path.dirname(GRUB), exist_ok=True)
    write(GRUB, 'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT intel_iommu=on iommu=pt"\n')
    write(APT, 'Acquire::http::Proxy "http://127.0.0.1:3142";\nAcquire::https::Proxy "http://127.0.0.1:3142";\n')
    run("systemctl", "mask", *NETWORKING)
    write(FLAG, "The main system has no internet; MC-OS Boxes' internet box has the network card.\n")
    if shutil.which("update-grub"):
        run("update-grub")


def turn_off():
    for f in (FLAG, APT, GRUB):
        if os.path.exists(f):
            os.unlink(f)
    run("systemctl", "unmask", *NETWORKING)
    if shutil.which("update-grub"):
        run("update-grub")
