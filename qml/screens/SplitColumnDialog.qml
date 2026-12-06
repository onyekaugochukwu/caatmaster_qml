import QtQuick
import QtQuick.Layouts
import "../components"

// Split column by delimiter, with a live preview from the real engine.
Modal {
    id: dlg
    width: 1000; height: 640
    title: "Split column by delimiter"
    subtitle: "Columns › Split · " + backend.datasetName + " · " + backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows"
    iconName: "split"
    footerNote: "Adds 2 columns · recorded as step " + (backend.stepCount + 1) + " · Ctrl Z to undo"

    property string column: "Description"
    property string delimiter: "Custom"
    property string custom: " – "
    property int maxSplits: 1
    function refresh() { backend.previewSplit(column, delimiter, custom, maxSplits) }
    onOpened: refresh()

    footer: [
        Btn { text: "Cancel"; onClicked: dlg.close() },
        Btn { text: "Apply"; kind: "primary"; iconName: "check"; implicitWidth: 100
              onClicked: { backend.applySplit(dlg.column, dlg.delimiter, dlg.custom, dlg.maxSplits, name1.text, name2.text); dlg.close() } }
    ]

    // ---- form
    Rectangle {
        id: form
        width: 340; height: parent.height
        color: theme.t.surface
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 20
            spacing: 16
            ColumnLayout { spacing: 6; Layout.fillWidth: true
                Text { text: "Column"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                SelectBox { Layout.fillWidth: true; model: backend.columnNames; hint: "Text"
                            Component.onCompleted: currentIndex = find(dlg.column)
                            onActivated: { dlg.column = currentText; dlg.refresh() } } }
            ColumnLayout { spacing: 8; Layout.fillWidth: true
                Text { text: "Delimiter"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                Flow { Layout.fillWidth: true; spacing: 6
                    Repeater {
                        model: ["Space", "Comma", "Tab", "Pipe", "Semicolon", "Dash", "Custom"]
                        Rectangle {
                            required property string modelData
                            readonly property bool on: dlg.delimiter === modelData
                            width: dl.implicitWidth + 24; height: 30; radius: 15
                            color: on ? theme.t.accentSoft : pma.containsMouse ? theme.t.hover : theme.t.surface
                            border.color: on ? theme.t.accent : theme.t.borderStrong
                            Text { id: dl; anchors.centerIn: parent; text: modelData; font.family: theme.t.fontUi; font.pixelSize: 12
                                   font.weight: parent.on ? Font.DemiBold : Font.Medium; color: parent.on ? theme.t.accentText : theme.t.text }
                            MouseArea { id: pma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: { dlg.delimiter = modelData; dlg.refresh() } }
                        }
                    }
                } }
            ColumnLayout { spacing: 6; Layout.fillWidth: true; visible: dlg.delimiter === "Custom"
                Text { text: "Custom delimiter"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                Field { Layout.fillWidth: true; mono: true; text: dlg.custom; onTextEdited: { dlg.custom = text; dlg.refresh() } }
                Text { text: "Space, en dash, space"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 } }
            RowLayout { spacing: 10; Layout.fillWidth: true
                ColumnLayout { spacing: 6; Layout.fillWidth: true
                    Text { text: "Split at"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                    SelectBox { Layout.fillWidth: true; model: ["First delimiter", "Every delimiter"]
                                onActivated: { dlg.maxSplits = currentIndex === 0 ? 1 : -1; dlg.refresh() } } }
                ColumnLayout { spacing: 6; Layout.fillWidth: true
                    Text { text: "Start from"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                    SelectBox { Layout.fillWidth: true; model: ["Left", "Right"] } } }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 56; radius: theme.t.radiusMd; color: "transparent"; border.color: theme.t.border
                RowLayout { anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12
                    Column { Layout.fillWidth: true; spacing: 2
                        Text { text: "Keep original column"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                        Text { text: dlg.column + " stays next to the new columns"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 } }
                    Toggle { checked: true } }
            }
            Item { Layout.fillHeight: true }
            ColumnLayout { spacing: 6; Layout.fillWidth: true
                Text { text: "New column names"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                RowLayout { spacing: 8; Layout.fillWidth: true
                    Field { id: name1; Layout.fillWidth: true; mono: true; text: "desc_item"; font.pixelSize: 12 }
                    Field { id: name2; Layout.fillWidth: true; mono: true; text: "desc_site"; font.pixelSize: 12 } } }
        }
    }

    // ---- preview
    Rectangle {
        anchors.left: form.right; anchors.right: parent.right; height: parent.height
        color: theme.t.surface2
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 20
            spacing: 12
            RowLayout { Layout.fillWidth: true; spacing: 8
                Text { text: "Live preview"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                Text { text: "first 9 rows"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Item { Layout.fillWidth: true }
                Chip { text: backend.previewSplitCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " split"; tone: "success"; iconName: "check" }
                Chip { text: backend.previewUnsplitCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " no delimiter"; tone: "warning" } }
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true
                radius: theme.t.radiusLg; color: theme.t.surface; border.color: theme.t.border; clip: true
                Column {
                    anchors.fill: parent; anchors.margins: 1
                    Rectangle {
                        width: parent.width; height: 38; color: theme.t.surface2; radius: theme.t.radiusLg
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
                        Row { anchors.fill: parent
                            Item { width: parent.width * 0.42; height: parent.height
                                Text { x: 14; anchors.verticalCenter: parent.verticalCenter; text: dlg.column; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold } }
                            Repeater { model: [name1.text, name2.text]
                                Rectangle { required property string modelData; width: parent.width * 0.29; height: parent.height; color: theme.t.accentSoft
                                    Row { x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                                        Rectangle { width: nl.implicitWidth + 8; height: 16; radius: 4; color: theme.t.accent; anchors.verticalCenter: parent.verticalCenter
                                            Text { id: nl; anchors.centerIn: parent; text: "NEW"; color: theme.t.onAccent; font.family: theme.t.fontUi; font.pixelSize: 9; font.weight: Font.Bold } }
                                        Text { text: modelData; color: theme.t.accentText; font.family: theme.t.fontMono; font.pixelSize: 12; font.weight: Font.DemiBold } } } } }
                    }
                    Repeater {
                        model: previewModel
                        Rectangle {
                            required property string before
                            required property var parts
                            required property string after1
                            required property string after2
                            required property bool split
                            width: parent.width; height: 40; color: theme.t.surface
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.rowLine }
                            Row { anchors.fill: parent
                                Item { width: parent.width * 0.42; height: parent.height
                                    Row { x: 14; anchors.verticalCenter: parent.verticalCenter
                                        Text { text: parts[0]; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                                        Rectangle { visible: split; width: dt.implicitWidth + 2; height: 18; radius: 4; color: theme.t.accentSoft; anchors.verticalCenter: parent.verticalCenter
                                            Text { id: dt; anchors.centerIn: parent; text: parts[1]; color: theme.t.accentText; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Bold } }
                                        Text { text: parts[2]; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } } }
                                Item { width: parent.width * 0.29; height: parent.height
                                    Rectangle { anchors.fill: parent; color: theme.t.accentSoft; opacity: 0.35 }
                                    Text { x: 12; anchors.verticalCenter: parent.verticalCenter; text: after1; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12 } }
                                Item { width: parent.width * 0.29; height: parent.height
                                    Rectangle { anchors.fill: parent; color: theme.t.accentSoft; opacity: 0.35 }
                                    Text { x: 12; anchors.verticalCenter: parent.verticalCenter; text: split ? after2 : "empty"
                                           color: split ? theme.t.text : theme.t.disabled; font.italic: !split; font.family: theme.t.fontUi; font.pixelSize: 12 } }
                            }
                        }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 40; radius: theme.t.radiusMd; color: theme.t.warningSoft
                Row { x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                    Icon { name: "info"; size: 15; color: theme.t.warningText; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "Rows without the delimiter keep their value in " + name1.text + " and leave " + name2.text + " empty."
                           color: theme.t.warningText; font.family: theme.t.fontUi; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
            }
        }
    }
}
