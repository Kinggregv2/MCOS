# MC-OS Boxes

What Secure MC-OS is built on, and an ordinary Debian 13 can use too. Like Qubes OS: programs run in
separate virtual machines ("boxes"), and only their windows show on the desktop.

- **Boxes** are QEMU/KVM machines on one shared Debian image. Programs are installed straight into a box and
  show up in the menu; there are no templates.
- **Windows** come over vsock through waypipe (locked in with bubblewrap) and `host/wlfilter.py`, which only lets
  known messages through, forces a title bar in the box's colour and keeps copied text inside its box until
  Meta+Shift+V.
- **Bridges** are the ways to the internet: make as many as you like, each box picks one. All of them leave through
  the internet box, so the router sees one device. Every Tor bridge has its own Tor, and with more than one,
  Tor's exits are divided (`guest/bridges.py`), so no two bridges come out at the same address.
- **The internet box** owns the network card. `mcos-boxes no-internet on` takes the internet away from the main
  system; its updates then come through that box, and apt checks Debian's signatures as always.

`host/` runs on the main system, `guest/` in the boxes. `build-image.sh` makes the image, `build-debs.sh` the packages,
`tests/` tries it with real virtual machines (in `.github/workflows/boxes.yml`).

Not there yet: 3D acceleration in boxes, microphones and cameras, USB devices, ARM.
