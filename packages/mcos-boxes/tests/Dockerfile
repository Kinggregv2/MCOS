# A Debian 13 with KDE's window manager and systemd, to try MC-OS Boxes in
FROM debian:trixie
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    systemd-sysv dbus dbus-user-session libpam-systemd sudo kwin-wayland kwin-style-breeze breeze plasma-integration \
    xvfb imagemagick procps wireguard-tools fonts-dejavu-core libgl1-mesa-dri pulseaudio ffmpeg libicu76 libsm6 libice6 libxcursor1 libxi6 libxrandr2 \
    xdotool wl-clipboard qemu-system-x86 qemu-utils seabios nftables iproute2 kmod pulseaudio-utils dbus-bin adduser \
    python3-pyqt6 python3-gi gir1.2-appstream-1.0 appstream apt-config-icons qt6-wayland e2fsprogs >/dev/null
RUN useradd -m -u 1000 -s /bin/bash -G sudo tester && systemctl mask NetworkManager systemd-networkd systemd-resolved || true
CMD ["/sbin/init"]
