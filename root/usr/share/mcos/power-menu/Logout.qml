// SPDX-License-Identifier: GPL-3.0-or-later
// MC OS's power menu: Sleep, Shut down, Restart, Update and restart. mcos-branding puts it over
// KDE's own (Fedora's Plasma keeps it with the desktop, Debian's with the look), so the start
// menu's power button, the computer's power button and Ctrl+Alt+Del all show it.
// It sticks to basic parts of KDE, so it runs on every Plasma 6.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Item {
    id: root

    // what KDE's shut-down program listens to
    signal logoutRequested()
    signal haltRequested()
    signal haltUpdateRequested()
    signal suspendRequested(int spdMethod)
    signal rebootRequested()
    signal rebootRequested2(int opt)
    signal rebootUpdateRequested()
    signal cancelRequested()
    signal lockScreenRequested()
    signal cancelSoftwareUpdateRequested()

    property color backgroundColor: "black"
    focus: true
    Keys.onEscapePressed: root.cancelRequested()

    Rectangle {
        anchors.fill: parent
        color: "black"
        opacity: 0.85
    }
    MouseArea {
        anchors.fill: parent
        onClicked: root.cancelRequested()
    }

    // starts MC-OS Update, then closes this screen once it has had time to go out
    Loader {
        id: updater
        source: "StartUpdate.qml"
    }
    Timer {
        id: closeSoon
        interval: 400
        onTriggered: root.cancelRequested()
    }

    component PowerButton: Item {
        id: button
        property string icon
        property string label
        signal clicked()

        implicitWidth: Kirigami.Units.gridUnit * 9
        implicitHeight: content.implicitHeight + Kirigami.Units.gridUnit * 2
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: label
        Accessible.onPressAction: button.clicked()
        Keys.onReturnPressed: button.clicked()
        Keys.onEnterPressed: button.clicked()
        Keys.onSpacePressed: button.clicked()

        Rectangle {
            anchors.fill: parent
            radius: Kirigami.Units.smallSpacing * 2
            color: "white"
            opacity: mouse.pressed ? 0.3 : (button.activeFocus || mouse.containsMouse ? 0.18 : 0)
        }
        ColumnLayout {
            id: content
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.gridUnit
            spacing: Kirigami.Units.largeSpacing
            Kirigami.Icon {
                Layout.alignment: Qt.AlignHCenter
                implicitWidth: Kirigami.Units.iconSizes.huge
                implicitHeight: Kirigami.Units.iconSizes.huge
                source: button.icon
                fallback: "system-reboot"
                color: "white"
            }
            Text {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                color: "white"
                font.pointSize: Kirigami.Theme.defaultFont.pointSize + 2
                text: button.label
                textFormat: Text.PlainText
            }
        }
        MouseArea {
            id: mouse
            anchors.fill: parent
            hoverEnabled: true
            onClicked: button.clicked()
        }
    }

    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: Kirigami.Units.gridUnit

        PowerButton {
            id: sleep
            objectName: "suspendButton"
            visible: spdMethods.SuspendState
            icon: "system-suspend"
            label: "Sleep"
            onClicked: root.suspendRequested(2)
            KeyNavigation.right: shutDown
        }
        PowerButton {
            id: shutDown
            objectName: "shutdownButton"
            focus: sdtype !== ShutdownType.ShutdownTypeReboot && sdtype !== ShutdownType.ShutdownTypeNone
            icon: "system-shutdown"
            label: "Shut down"
            onClicked: root.haltRequested()
            KeyNavigation.right: restart
        }
        PowerButton {
            id: restart
            objectName: "rebootButton"
            focus: sdtype === ShutdownType.ShutdownTypeReboot
            icon: "system-reboot"
            label: "Restart"
            onClicked: root.rebootRequested()
            KeyNavigation.right: update
        }
        PowerButton {
            id: update
            objectName: "updateButton"
            icon: "system-reboot-update"
            label: "Update and restart"
            onClicked: {
                if (updater.item) {
                    updater.item.start();
                }
                closeSoon.start();
            }
            KeyNavigation.right: logOut.visible ? logOut : null
        }
        // only when something asked for exactly this (a setting that needs a new login)
        PowerButton {
            id: logOut
            objectName: "logoutButton"
            visible: sdtype === ShutdownType.ShutdownTypeNone
            focus: visible
            icon: "system-log-out"
            label: "Log out"
            onClicked: root.logoutRequested()
        }
    }
    Text {
        anchors.top: row.bottom
        anchors.topMargin: Kirigami.Units.gridUnit * 2
        anchors.horizontalCenter: parent.horizontalCenter
        color: "white"
        opacity: 0.7
        font.pointSize: Kirigami.Theme.defaultFont.pointSize
        text: "Press Esc or click anywhere to go back"
        textFormat: Text.PlainText
    }

    Component.onCompleted: {
        if (sdtype === ShutdownType.ShutdownTypeNone) logOut.forceActiveFocus();
        else if (sdtype === ShutdownType.ShutdownTypeReboot) restart.forceActiveFocus();
        else shutDown.forceActiveFocus();
    }
}
