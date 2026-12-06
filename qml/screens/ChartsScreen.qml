import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Controls.Basic as C
import "../components"

// Chart builder over the engine's VisualizationService, rendered in the app theme.
Item {
    id: root
    property int sel: 0
    property var values: ({})
    property int rev: 0
    readonly property var type: backend.chartTypes[sel] || ({ params: [] })
    function setValue(k, v) { var o = values; o[k] = v; values = o; rev++; renderTimer.restart() }
    function guess(p) {
        var cols = backend.columnProfiles, want = p.numeric ? "num" : /x_column/.test(p.key) ? "date" : "text"
        for (var i = 0; i < cols.length; i++)
            if (cols[i].kind === want && (want !== "text" || cols[i].note !== "all unique")) return p.multi ? [cols[i].name] : cols[i].name
        if (p.key === "x_column") for (var j = 0; j < cols.length; j++) if (cols[j].kind === "num") return cols[j].name
        return p.multi ? [] : (cols.length ? cols[0].name : "")
    }
    function pick(i) {
        sel = i; var v = {}; var ps = backend.chartTypes[i].params
        for (var k = 0; k < ps.length; k++) if (ps[k].required) v[ps[k].key] = guess(ps[k])
        values = v; rev++; renderTimer.restart()
    }
    function render() { if (backend.hasDataset && visible) backend.renderChart(type.key, values, canvas.width, canvas.height, titleField.text) }
    Timer { id: renderTimer; interval: 200; onTriggered: root.render() }
    onVisibleChanged: if (visible) renderTimer.restart()
    Component.onCompleted: if (backend.chartTypes.length > 1) pick(1)
    Connections { target: backend; function onDatasetChanged() { if (root.visible) root.pick(root.sel) } }
    Connections { target: theme; function onChanged() { renderTimer.restart() } }
    FileDialog { id: saveImg; fileMode: FileDialog.SaveFile; defaultSuffix: "png"; nameFilters: ["PNG image (*.png)"]; onAccepted: backend.saveChartImage(String(selectedFile)) }

    Rectangle {
        id: side
        width: 300; height: parent.height; color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        C.ScrollView {
            anchors.fill: parent; contentWidth: availableWidth
            C.ScrollBar.vertical: ThinScrollBar {}
            ColumnLayout {
                width: 300 - 28; x: 14; spacing: 10
                Item { implicitHeight: 6 }
                Text { text: "Chart type"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold }
                GridLayout {
                    Layout.fillWidth: true; columns: 2; rowSpacing: 6; columnSpacing: 6
                    Repeater {
                        model: backend.chartTypes
                        Rectangle {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: 36; radius: theme.t.radiusMd
                            color: index === root.sel ? theme.t.accentSoft : cma.containsMouse ? theme.t.hover : theme.t.surface
                            border.color: index === root.sel ? theme.t.accent : theme.t.border
                            Text { x: 10; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 16; elide: Text.ElideRight
                                   text: modelData.label; color: index === root.sel ? theme.t.accentText : theme.t.text
                                   font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: index === root.sel ? Font.DemiBold : Font.Normal }
                            MouseArea { id: cma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.pick(index) }
                        }
                    }
                }
                Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: root.type.description || ""; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border; Layout.topMargin: 4 }
                Text { text: "Title"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                Field { id: titleField; Layout.fillWidth: true; placeholderText: "Optional"; onTextEdited: renderTimer.restart() }
                Repeater {
                    model: root.type.params
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true; spacing: 5
                        Row { spacing: 6
                            Text { text: modelData.label; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                            Text { visible: !modelData.required; text: "optional"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; anchors.verticalCenter: parent.verticalCenter } }
                        Loader {
                            Layout.fillWidth: true
                            property var p: modelData
                            sourceComponent: modelData.multi ? multiC : singleC
                        }
                    }
                }
                Item { implicitHeight: 12 }
            }
        }
        Component { id: singleC
            SelectBox {
                readonly property string none: "(none)"
                model: parent.p.required ? backend.columnNames : [none].concat(backend.columnNames)
                Component.onCompleted: currentIndex = Math.max(0, find(String(root.values[parent.p.key] || none)))
                Connections { target: root; function onRevChanged() { var i = find(String(root.values[parent.p.key] || (parent.p.required ? "" : none))); if (i >= 0 && i !== currentIndex) currentIndex = i } }
                onActivated: root.setValue(parent.p.key, currentText === none ? "" : currentText) } }
        Component { id: multiC
            MultiSelect { options: backend.columnNames; placeholder: "Choose columns"
                          value: { root.rev; var x = root.values[parent.p.key]; return x ? Array.prototype.slice.call(x) : [] }
                          onEdited: root.setValue(parent.p.key, value) } }
    }

    ColumnLayout {
        anchors.left: side.right; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.margins: 20; spacing: 12
        RowLayout { Layout.fillWidth: true; spacing: 8
            ColumnLayout { spacing: 4
                Text { text: "Charts"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 23; font.weight: Font.DemiBold }
                Text { text: backend.hasDataset ? backend.datasetName + " · " + backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows" : "Open a dataset to chart it"
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } }
            Item { Layout.fillWidth: true }
            Btn { text: "Save image"; iconName: "download"; enabled: backend.chartUrl !== "" && backend.chartError === ""; onClicked: saveImg.open() }
            Btn { text: "Add to report"; kind: "primary"; iconName: "pin"; enabled: backend.chartUrl !== "" && backend.chartError === "" && backend.hasProject; onClicked: backend.pinChart() }
        }
        Card {
            Layout.fillWidth: true; Layout.fillHeight: true; padding: 12
            Item {
                id: canvas; anchors.fill: parent
                onWidthChanged: renderTimer.restart(); onHeightChanged: renderTimer.restart()
                Image { anchors.fill: parent; source: backend.chartUrl; fillMode: Image.PreserveAspectFit; smooth: true; mipmap: true
                        visible: backend.chartError === ""; asynchronous: true; cache: false }
                Column { anchors.centerIn: parent; spacing: 8; visible: backend.chartError !== ""; width: Math.min(460, parent.width - 40)
                    Icon { anchors.horizontalCenter: parent.horizontalCenter; name: "chart"; size: 26; color: theme.t.text3 }
                    Text { width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; text: backend.chartError
                           color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } }
            }
        }
        RowLayout { Layout.fillWidth: true; visible: backend.pinnedCharts.length > 0; spacing: 6
            Text { text: "In the report:"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Repeater { model: backend.pinnedCharts
                Chip { required property var modelData; text: modelData.title + " · " + modelData.dataset; tone: "accent"; iconName: "pin" } }
            Item { Layout.fillWidth: true } }
    }
}
