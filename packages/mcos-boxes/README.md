# MC-OS Boxes

What Secure MC-OS is built on, and an ordinary Debian 13 can use too. Like Qubes OS: programs run in
separate virtual machines ("boxes"), and only their windows show on the desktop.

- **Boxes** are QEMU/KVM machines on one shared Debian image. Programs are installed straight into a box and
  show up in the menu; there are no templates.
- **Windows** come over vsock through `host/wlfilter.py`, which only lets known messages through and forces a title
  bar in the box's colour. Their pictures are in memory the box shares with the main system (`guest/screen.py`
  puts them there), so windows keep up with big and fast monitors.
- **Copying**: every box has its own clipboard. Ctrl+Shift+C copies from the window in front to the main system,
  Ctrl+Shift+V pastes from there into the window in front. In terminals they also work inside the box.
- **Bridges** are the ways to the internet: make as many as you like, each box picks one. All of them leave through
  the internet box, so the router sees one device. Every Tor bridge has its own Tor, and with more than one,
  Tor's exits are divided (`guest/bridges.py`), so no two bridges come out at the same address.
- **VPN bridges** use the WireGuard file that VPN companies give out (Surfshark, Proton VPN, NordVPN, IVPN and
  others). `host/vpnfile.py` only takes the keys and addresses from it. When the VPN stops, its boxes have no
  internet; there's no way around it in the firewall or the routes.
- **Files to other boxes and to the main system**: right-click a file in a box, "Send to…"; the main system asks where
  to. For the main system, pictures are opened in a new box that's deleted right after, and only their pixels come
  back (`host/receive.py`). Text is checked to be text. Anything else goes into a zip, after a warning.
- **The internet box** owns the network card. `mcos-boxes no-internet on` takes the internet away from the main
  system; its updates then come through that box, and apt checks Debian's signatures as always.

`host/` runs on the main system, `guest/` in the boxes. `build-image.sh` makes the image, `build-debs.sh` the packages,
`tests/` tries it with real virtual machines (in `.github/workflows/boxes.yml`).

Not there yet: 3D acceleration in boxes, microphones and cameras, USB devices, ARM.
