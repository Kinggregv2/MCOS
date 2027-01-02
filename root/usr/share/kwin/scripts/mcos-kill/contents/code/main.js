// MC-OS: Alt+F4 ends the program in front at once (SIGKILL), even one that hangs or would ask
// something first. The desktop, panels and KDE's own pop-ups are only closed, like before.
// mcos-kill@.service does the killing: a KWin script can't.
registerShortcut("MC-OS Kill Program", "Kill the program in front", "Alt+F4", function () {
    var w = workspace.activeWindow;
    if (!w) {
        return;
    }
    if (w.desktopWindow || w.dock || w.specialWindow || w.pid <= 1) {
        w.closeWindow();
        return;
    }
    // a Secure MC-OS box shows all its windows through one process, which is told to kill only
    // the program in front
    var box = String(w.resourceClass).indexOf("mcos.box.") === 0 || String(w.desktopFileName).indexOf("mcos.box.") === 0;
    callDBus("org.freedesktop.systemd1", "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager",
        "StartUnit", "mcos-kill@" + (box ? "box" : "") + w.pid + ".service", "replace", function () {});
});
