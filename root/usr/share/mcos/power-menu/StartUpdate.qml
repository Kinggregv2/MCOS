// SPDX-License-Identifier: GPL-3.0-or-later
// Starts MC-OS Update's "Update and restart" (usr/lib/systemd/user/mcos-update-restart.service),
// which goes on after the power menu has closed. (Its own file: without this KDE part, the rest
// of the power menu still works.)
import QtQuick
import org.kde.plasma.workspace.dbus as DBus

QtObject {
    function start() {
        DBus.SessionBus.asyncCall({
            "service": "org.freedesktop.systemd1",
            "path": "/org/freedesktop/systemd1",
            "iface": "org.freedesktop.systemd1.Manager",
            "member": "StartUnit",
            "arguments": ["mcos-update-restart.service", "replace"],
            "signature": "(ss)"
        });
    }
}
