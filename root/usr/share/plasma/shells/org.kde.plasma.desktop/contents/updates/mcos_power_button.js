// MC-OS, once per person: the start menu has MC OS's logo and one power button, which opens MC-OS's power menu
// (Sleep, Shut down, Restart, Update and restart) instead of KDE's row of buttons.
panels().forEach(function (panel) {
    ["org.kde.plasma.kickoff"].forEach(function (type) {
        panel.widgets(type).forEach(function (menu) {
            menu.currentConfigGroup = ["General"];
            menu.writeConfig("systemFavorites", "shutdown");
            menu.writeConfig("primaryActions", 3);
            menu.writeConfig("icon", "mcos");
        });
    });
});
