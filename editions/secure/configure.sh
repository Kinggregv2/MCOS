# shellcheck shell=bash
# Secure MC OS. Loaded by editions/debian/configure.sh inside the new system, after everything else is set up.

# the main system has no internet: the network cards belong to the internet box
mkdir -p /etc/mcos-boxes
python3 -c 'import sys; sys.path.insert(0, "/usr/lib/mcos-boxes"); sys.dont_write_bytecode = True; import lockdown; lockdown.turn_on()'
[[ -e /etc/mcos-boxes/no-internet && -e /etc/apt/apt.conf.d/50mcos-boxes ]]
systemctl is-enabled mcos-boxes.service
# MC-OS Boxes does this one, through the internet box
systemctl disable mcos-timezone.service
systemctl --global disable mcos-minecraft-updater.service
# the internet box isn't there yet when the computer starts
mkdir -p /etc/systemd/system/mcos-nvidia-setup.service.d
printf '[Unit]\nStartLimitIntervalSec=0\n[Service]\nRestart=on-failure\nRestartSec=120\n' >/etc/systemd/system/mcos-nvidia-setup.service.d/secure.conf

# programs that only make sense with internet, or that open downloaded files here
mkdir -p /usr/local/share/applications
for app in mcos-apps mcos-extract mcos-sandbox; do
    [[ -e /usr/share/applications/$app.desktop ]]
    printf '[Desktop Entry]\nType=Application\nName=%s\nHidden=true\n' "$app" >/usr/local/share/applications/$app.desktop
done
printf '[Default Applications]\n' >/etc/xdg/mimeapps.list

# the taskbar: files, boxes, throwaway browser, settings
bar=/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/mcos_taskbar.js
sed -i 's/preferred:\/\/browser,/applications:mcos-boxes.desktop,applications:mcos-boxes-throwaway.desktop,/; s/applications:mcos-store.desktop,//' $bar
grep -q mcos-boxes-throwaway $bar && ! grep -q mcos-store.desktop $bar

# nothing here may go around the boxes
for program in NetworkManager flatpak firefox-esr; do
    if command -v $program; then echo "$program doesn't belong on Secure MC OS"; exit 1; fi
done
