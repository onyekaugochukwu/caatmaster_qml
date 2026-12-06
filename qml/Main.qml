import QtQuick
import QtQuick.Window
import "components"
import "screens"

Window {
    id: win
    width: initialSize.w; height: initialSize.h
    minimumWidth: 1100; minimumHeight: 700
    visible: true
    flags: Qt.Window | Qt.FramelessWindowHint
    color: theme.t.app
    title: "CaatMaster"

    property string screen: initialScreen === "split" ? "workspace" : initialScreen

    TitleBar {
        id: titleBar
        width: parent.width
        window: win
        crumbs: win.screen === "sql" ? ["Acme Foods Plc", "FY2026 GL Audit", "SQL"]
              : win.screen === "gallery" ? ["Design system", "Components"]
              : ["Acme Foods Plc", "FY2026 GL Audit", backend.datasetName]
    }

    NavRail {
        id: rail
        anchors.top: titleBar.bottom; anchors.bottom: parent.bottom
        current: win.screen === "workspace" ? "data" : win.screen
        items: [
            { key: "home", label: "Home", icon: "home" },
            { key: "data", label: "Data", icon: "database" },
            { key: "sql", label: "SQL", icon: "code" },
            { key: "tests", label: "Tests", icon: "chart" },
            { key: "findings", label: "Findings", icon: "flag", badge: "3" },
            { key: "reports", label: "Reports", icon: "file" },
            { key: "ai", label: "AI assistant", icon: "sparkle" }
        ]
        bottomItems: [ { key: "gallery", label: "Components", icon: "sliders" }, { key: "settings", label: "Settings", icon: "settings" } ]
        onActivated: function(key) {
            if (key === "data") win.screen = "workspace"
            else if (key === "sql" || key === "gallery") win.screen = key
            else toast.show("Not part of this prototype yet", "info")
        }
    }

    Item {
        anchors.left: rail.right; anchors.right: parent.right; anchors.top: titleBar.bottom; anchors.bottom: parent.bottom
        WorkspaceScreen { anchors.fill: parent; visible: win.screen === "workspace"; onSplitRequested: splitDialog.open() }
        SqlScreen { anchors.fill: parent; visible: win.screen === "sql" }
        GalleryScreen { anchors.fill: parent; visible: win.screen === "gallery" }
    }

    // Dimmed backdrop behind dialogs (drawn in the window, under the popup layer).
    Rectangle { anchors.fill: parent; color: theme.t.scrim; visible: splitDialog.visible; z: 50
                MouseArea { anchors.fill: parent } }

    SplitColumnDialog { id: splitDialog }

    Toast { id: toast; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 28; z: 100 }
    Connections { target: backend; function onToast(msg, kind) { toast.show(msg, kind) } }

    Component.onCompleted: if (initialScreen === "split") splitDialog.open()
}
