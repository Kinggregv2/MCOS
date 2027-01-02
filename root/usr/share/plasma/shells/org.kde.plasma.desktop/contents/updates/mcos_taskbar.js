// MC-OS, once per person: files, web browser, MCOS Store and settings on the taskbar, if nobody
// changed what's there.
panels().forEach(function (panel) {
    ["org.kde.plasma.icontasks", "org.kde.plasma.taskmanager"].forEach(function (type) {
        panel.widgets(type).forEach(function (bar) {
            bar.currentConfigGroup = ["General"];
            var now = String(bar.readConfig("launchers", ""));
            if (now === "" || now.indexOf("org.kde.discover") >= 0) {
                bar.writeConfig("launchers", "preferred://filemanager,preferred://browser," +
                    "applications:mcos-store.desktop,applications:systemsettings.desktop");
            }
        });
    });
});
