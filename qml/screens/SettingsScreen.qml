import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

Item {
    id: root
    signal aiSettingsRequested()
    property int tab: 0
    readonly property var tabs: ["Appearance", "AI", "Models", "Account", "About"]

    Rectangle {
        id: side; width: 220; height: parent.height; color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        Column {
            x: 12; y: 16; width: parent.width - 24; spacing: 2
            Text { text: "Settings"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 16; font.weight: Font.DemiBold; leftPadding: 6; bottomPadding: 10 }
            Repeater {
                model: root.tabs
                Rectangle {
                    required property string modelData
                    required property int index
                    width: parent.width; height: 34; radius: theme.t.radiusMd
                    color: index === root.tab ? theme.t.accentSoft : sma.containsMouse ? theme.t.hover : "transparent"
                    Text { x: 12; anchors.verticalCenter: parent.verticalCenter; text: modelData; font.family: theme.t.fontUi; font.pixelSize: 13
                           color: index === root.tab ? theme.t.accentText : theme.t.text; font.weight: index === root.tab ? Font.DemiBold : Font.Normal }
                    MouseArea { id: sma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.tab = index }
                }
            }
        }
    }

    C.ScrollView {
        anchors.left: side.right; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        contentWidth: availableWidth
        C.ScrollBar.vertical: ThinScrollBar {}
        ColumnLayout {
            x: 32; width: Math.min(820, parent.width - 64); spacing: 18
            Item { implicitHeight: 12 }
            Text { text: root.tabs[root.tab]; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 23; font.weight: Font.DemiBold }

            // ------------------------------------------------ appearance
            ColumnLayout {
                visible: root.tab === 0; Layout.fillWidth: true; spacing: 12
                Text { text: "Theme"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                GridLayout {
                    Layout.fillWidth: true; columns: 2; rowSpacing: 12; columnSpacing: 12
                    Repeater {
                        model: theme.names
                        Rectangle {
                            id: tcard
                            required property var modelData
                            readonly property var c: theme.preview(modelData.key)
                            readonly property bool on: theme.name === modelData.key
                            Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: 150; radius: theme.t.radiusLg
                            color: c.app; border.width: on ? 2 : 1; border.color: on ? theme.t.accent : theme.t.border
                            Rectangle { x: 12; y: 12; width: parent.width - 24; height: 90; radius: 8; color: tcard.c.surface; border.color: tcard.c.border
                                Rectangle { x: 10; y: 10; width: 60; height: 8; radius: 4; color: tcard.c.text }
                                Rectangle { x: 10; y: 26; width: parent.width * 0.6; height: 6; radius: 3; color: tcard.c.text3 }
                                Rectangle { x: 10; y: 38; width: parent.width * 0.45; height: 6; radius: 3; color: tcard.c.text3 }
                                Rectangle { x: 10; y: 58; width: 64; height: 20; radius: 6; color: tcard.c.accent }
                                Rectangle { x: 82; y: 58; width: 52; height: 20; radius: 6; color: tcard.c.accentSoft } }
                            Row { x: 14; y: 114; spacing: 8
                                Text { text: tcard.modelData.label; color: tcard.c.text; font.family: tcard.c.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                                Icon { visible: tcard.on; name: "check"; size: 14; color: theme.t.accent; stroke: 2.5 } }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { theme.setTheme(tcard.modelData.key); backend.setSetting("ui/theme", tcard.modelData.key) } }
                        }
                    }
                }
            }

            // ------------------------------------------------ AI
            ColumnLayout {
                visible: root.tab === 1; Layout.fillWidth: true; spacing: 12
                Card { Layout.fillWidth: true; implicitHeight: 76; padding: 16
                    RowLayout { anchors.fill: parent
                        Column { Layout.fillWidth: true; spacing: 3
                            Text { text: "Provider"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { text: backend.aiProviderLabel; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } }
                        Btn { text: "Manage providers"; iconName: "settings"; onClicked: root.aiSettingsRequested() } } }
                Text { text: "AI activity log"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: "Every prompt sent to an AI provider and what came back, kept on this computer for review."
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Text { visible: backend.aiAuditLog.length === 0; text: "No AI calls yet."; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
                Repeater {
                    model: backend.aiAuditLog
                    Card { required property var modelData; Layout.fillWidth: true; implicitHeight: lc.implicitHeight + 24; padding: 12; elevation: 0
                        Column { id: lc; width: parent.width; spacing: 4
                            Text { text: modelData.when + "  ·  " + modelData.provider + " " + modelData.model + "  ·  " + modelData.task; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                            Text { width: parent.width; text: modelData.prompt; wrapMode: Text.Wrap; maximumLineCount: 3; elide: Text.ElideRight; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12 } } }
                }
            }

            // ------------------------------------------------ models
            ColumnLayout {
                visible: root.tab === 2; Layout.fillWidth: true; spacing: 12
                Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: "Models trained with the Machine learning operations. Use one on new data with the Predict operation."
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 }
                Text { visible: backend.mlModels.length === 0; text: "No trained models yet."; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
                Repeater {
                    model: backend.mlModels
                    Card { required property var modelData; Layout.fillWidth: true; implicitHeight: 64; padding: 14
                        RowLayout { anchors.fill: parent
                            Column { Layout.fillWidth: true; spacing: 3
                                Text { text: modelData.name; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                                Text { text: [modelData.algorithm, modelData.target ? "predicts " + modelData.target : "", modelData.metric, modelData.created].filter(function(s){ return !!s }).join(" · ")
                                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } }
                            Btn { kind: "ghost"; compact: true; iconName: "trash"; implicitWidth: 30; onClicked: backend.deleteMlModel(modelData.id) } } }
                }
            }

            // ------------------------------------------------ account
            ColumnLayout {
                visible: root.tab === 3; Layout.fillWidth: true; spacing: 12
                Text { text: "Your name on reports"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                Field { Layout.preferredWidth: 360; text: backend.settings.author; placeholderText: "e.g. Ada Obi"; onEditingFinished: backend.setSetting("report/author", text) }
                Item { implicitHeight: 6 }
                Card { Layout.fillWidth: true; implicitHeight: 84; padding: 16
                    RowLayout { anchors.fill: parent
                        Column { Layout.fillWidth: true; spacing: 3
                            Text { text: "Require sign-in at startup"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { width: parent.width; wrapMode: Text.Wrap; text: "Attributes saved work to a named user on shared machines. Takes effect next time CaatMaster starts."
                                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } }
                        Toggle { checked: backend.settings.authEnabled; onToggled: backend.setSetting("auth/enabled", checked) } } }
                Btn { visible: backend.userName !== "" && backend.settings.authEnabled; text: "Sign out"; iconName: "log-out"; onClicked: backend.signOut() }
            }

            // ------------------------------------------------ about
            ColumnLayout {
                visible: root.tab === 4; Layout.fillWidth: true; spacing: 10
                Row { spacing: 12
                    Rectangle { width: 44; height: 44; radius: 12; color: theme.t.accent
                        Icon { anchors.centerIn: parent; name: "check"; size: 24; color: theme.t.onAccent; stroke: 3 } }
                    Column { anchors.verticalCenter: parent.verticalCenter; spacing: 2
                        Text { text: "CaatMaster"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 18; font.weight: Font.DemiBold }
                        Text { text: "Audit analytics for Windows"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } } }
                Repeater {
                    model: [["CaatMaster engine", backend.about.engine], ["Python", backend.about.python], ["Qt for Python", backend.about.qt], ["Polars", backend.about.polars], ["DuckDB", backend.about.duckdb], ["System", backend.about.os]]
                    RowLayout { required property var modelData; Layout.preferredWidth: 360
                        Text { text: modelData[0]; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13; Layout.fillWidth: true }
                        Text { text: modelData[1]; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium } }
                }
            }
            Item { implicitHeight: 24 }
        }
    }
}
