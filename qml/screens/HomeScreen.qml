import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// Start page: quick actions, the open project, recent projects.
Item {
    id: root
    signal newProject()
    signal openProject()
    signal importData()
    signal openRecent(string path)
    signal continueWork()

    C.ScrollView {
        anchors.fill: parent
        contentWidth: availableWidth
        C.ScrollBar.vertical: ThinScrollBar {}
        ColumnLayout {
            width: Math.min(1080, root.width - 96)
            x: (root.width - width) / 2
            spacing: 28
            Item { implicitHeight: 24 }
            ColumnLayout { spacing: 6
                Text { text: "Welcome to CaatMaster"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 30; font.weight: Font.DemiBold; font.letterSpacing: -0.5 }
                Text { text: "Audit analytics on your desktop: import ledgers, transform them step by step, test and report."
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 14 } }

            // ---------------------------------------------- quick actions
            RowLayout {
                Layout.fillWidth: true; spacing: 14
                Repeater {
                    model: [
                        { t: "New project", d: "Start an engagement with its own datasets and parameters", i: "plus", a: "new", primary: true },
                        { t: "Open project", d: "Continue from a .caat file on this computer", i: "folder-open", a: "open" },
                        { t: "Import data", d: "CSV, Excel, JSON, Parquet or text files", i: "upload", a: "import" },
                        { t: "Sample project", d: "A fictional GL audit to explore every feature", i: "sparkle", a: "sample" }
                    ]
                    Card {
                        id: qa
                        required property var modelData
                        Layout.fillWidth: true; Layout.preferredHeight: 132; padding: 18
                        elevation: qma.containsMouse ? 2 : 1
                        border.color: qma.containsMouse ? theme.t.accent : theme.t.border
                        Column { spacing: 10
                            Rectangle { width: 36; height: 36; radius: 10; color: qa.modelData.primary ? theme.t.accent : theme.t.accentSoft
                                Icon { anchors.centerIn: parent; name: qa.modelData.i; size: 18; color: qa.modelData.primary ? theme.t.onAccent : theme.t.accentText } }
                            Text { text: qa.modelData.t; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { text: qa.modelData.d; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; width: qa.width - 36; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight }
                        }
                        MouseArea { id: qma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: { var a = qa.modelData.a
                                if (a === "new") root.newProject(); else if (a === "open") root.openProject()
                                else if (a === "import") root.importData(); else { backend.openSampleProject(); root.continueWork() } } }
                    }
                }
            }

            // ---------------------------------------------- current project
            Card {
                visible: backend.hasProject
                Layout.fillWidth: true; Layout.preferredHeight: 96; padding: 20
                RowLayout {
                    anchors.fill: parent; spacing: 16
                    Rectangle { width: 48; height: 48; radius: 12; color: theme.t.accentSoft
                        Text { anchors.centerIn: parent; text: backend.projectName.substring(0, 2).toUpperCase(); color: theme.t.accentText
                               font.family: theme.t.fontDisplay; font.pixelSize: 17; font.weight: Font.Bold } }
                    ColumnLayout { spacing: 5; Layout.fillWidth: true
                        RowLayout { spacing: 8
                            Text { text: backend.projectName; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 17; font.weight: Font.DemiBold }
                            Chip { text: (backend.projectInfo.phase || "").replace(/^./, function(c){ return c.toUpperCase() }); tone: "accent"; visible: text !== "" }
                            Chip { text: backend.dirty ? "Unsaved changes" : "Saved"; tone: backend.dirty ? "warning" : "success" } }
                        Text { text: [backend.clientName, backend.projectInfo.type, backend.datasetCount + " datasets", backend.projectPath || "not saved yet"].filter(function(s){ return !!s }).join("   ·   ")
                               color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; elide: Text.ElideMiddle; Layout.fillWidth: true } }
                    Btn { text: "Continue"; kind: "primary"; trailingIcon: "chevron-right"; onClicked: root.continueWork() }
                }
            }

            // ---------------------------------------------- recent
            ColumnLayout {
                Layout.fillWidth: true; spacing: 10
                RowLayout { Layout.fillWidth: true
                    Text { text: "Recent projects"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 16; font.weight: Font.DemiBold }
                    Item { Layout.fillWidth: true }
                    Btn { kind: "ghost"; compact: true; text: "Browse…"; iconName: "folder-open"; onClicked: root.openProject() } }
                Card {
                    Layout.fillWidth: true; padding: 0
                    Layout.preferredHeight: Math.max(1, backend.recentProjects.length) * 56 + (backend.recentProjects.length ? 0 : 60)
                    Column {
                        anchors.fill: parent
                        Item { visible: backend.recentProjects.length === 0; width: parent.width; height: 116
                            Column { anchors.centerIn: parent; spacing: 8
                                Icon { anchors.horizontalCenter: parent.horizontalCenter; name: "history"; size: 22; color: theme.t.text3 }
                                Text { text: "Projects you save or open will appear here"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 } } }
                        Repeater {
                            model: backend.recentProjects
                            Rectangle {
                                id: rr
                                required property var modelData
                                required property int index
                                width: parent.width; height: 56; color: rma.containsMouse ? theme.t.hover : "transparent"
                                radius: theme.t.radiusLg
                                Rectangle { visible: rr.index > 0; width: parent.width - 32; x: 16; height: 1; color: theme.t.rowLine }
                                Icon { x: 20; anchors.verticalCenter: parent.verticalCenter; name: "file"; size: 18; color: theme.t.accentText }
                                Column { x: 52; anchors.verticalCenter: parent.verticalCenter; spacing: 3; width: parent.width - 360
                                    Text { text: rr.modelData.name; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                                    Text { text: rr.modelData.folder; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; elide: Text.ElideMiddle; width: parent.width } }
                                Text { anchors.right: actions.left; anchors.rightMargin: 16; anchors.verticalCenter: parent.verticalCenter
                                       text: rr.modelData.when; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                                Row { id: actions; anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 2
                                    Btn { kind: "ghost"; compact: true; iconName: "pin"; implicitWidth: 28; opacity: rr.modelData.pinned ? 1 : rma.containsMouse ? 0.6 : 0
                                          onClicked: backend.togglePinRecent(rr.modelData.path) }
                                    Btn { kind: "ghost"; compact: true; iconName: "x"; implicitWidth: 28; opacity: rma.containsMouse ? 0.6 : 0
                                          onClicked: backend.removeRecent(rr.modelData.path) } }
                                MouseArea { id: rma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; z: -1
                                            onClicked: root.openRecent(rr.modelData.path) }
                            }
                        }
                    }
                }
            }
            Item { implicitHeight: 24 }
        }
    }
}
