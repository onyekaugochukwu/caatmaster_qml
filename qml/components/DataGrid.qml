import QtQuick
import QtQuick.Controls.Basic as C

// Data grid over a PolarsTableModel: profiled column headers (type badge,
// data-quality bar, note), formatted cells, row numbers, row selection.
Rectangle {
    id: root
    property var model
    property var profiles: []            // backend column profiles, one per column
    property bool compact: true
    property int selectedRow: -1
    property bool showProfiles: true
    property string activeColumn: ""
    signal headerClicked(int column, string name)
    signal headerMenu(int column, string name, var anchorItem)
    readonly property int rowH: compact ? 30 : 36
    color: theme.t.surface
    radius: theme.t.radiusLg
    border.color: theme.t.border
    clip: true

    function revealColumn(c) { table.positionViewAtColumn(c, TableView.AlignRight) }
    function widthFor(c) {
        var p = root.profiles[c]
        if (!p) return 120
        var n = p.name.length
        if (p.kind === "num") return Math.max(130, n * 8 + 72)
        if (p.kind === "date") return Math.max(120, n * 8 + 70)
        if (/desc|reason|detail|note|memo|raw/i.test(p.name)) return 300
        return Math.max(116, n * 8 + 70)
    }

    Rectangle {   // header background strip
        x: 1; y: 1; width: parent.width - 2; height: header.height
        color: theme.t.surface2; radius: theme.t.radiusLg
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: theme.t.radiusLg; color: theme.t.surface2 }
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
    }

    C.HorizontalHeaderView {
        id: header
        syncView: table
        x: rowNums.width + 1; y: 1
        width: parent.width - rowNums.width - 2
        height: root.showProfiles ? 60 : 36
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        delegate: Item {
            id: hc
            required property int column
            required property var display
            readonly property var p: root.profiles[column] || ({})
            implicitWidth: root.widthFor(column)
            implicitHeight: header.height
            Rectangle { anchors.fill: parent; color: hc.p.isNew ? theme.t.accentSoft : hma.containsMouse ? theme.t.hover : "transparent" }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 2; color: theme.t.accent
                        visible: root.activeColumn !== "" && root.activeColumn === hc.p.name }
            MouseArea { id: hma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        acceptedButtons: Qt.LeftButton | Qt.RightButton
                        onClicked: function(m) { root.headerClicked(hc.column, hc.p.name || "")
                            if (m.button === Qt.RightButton || m.x > width - 28) root.headerMenu(hc.column, hc.p.name || "", hc) } }
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.rowLine }
            Row {
                x: 10; y: 10; spacing: 7
                width: parent.width - 20
                Rectangle {
                    width: bt.implicitWidth + 8; height: 16; radius: 4
                    anchors.verticalCenter: parent.verticalCenter
                    color: hc.p.kind === "num" ? theme.t.successSoft : hc.p.kind === "date" ? theme.t.warningSoft
                         : hc.p.kind === "bool" ? theme.t.accentSoft : theme.t.hover
                    Text { id: bt; anchors.centerIn: parent; text: hc.p.badge || ""; font.family: theme.t.fontUi; font.pixelSize: 10; font.weight: Font.Bold
                           color: hc.p.kind === "num" ? theme.t.successText : hc.p.kind === "date" ? theme.t.warningText
                                : hc.p.kind === "bool" ? theme.t.accentText : theme.t.text2 }
                }
                Text { text: hc.display; color: hc.p.isNew ? theme.t.accentText : theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12
                       font.weight: Font.DemiBold; elide: Text.ElideRight; width: parent.width - 40; anchors.verticalCenter: parent.verticalCenter }
            }
            Icon { name: "chevron-down"; size: 12; color: theme.t.text3; stroke: 2.2; anchors.right: parent.right; anchors.rightMargin: 9; y: 12 }
            Item {
                visible: root.showProfiles
                x: 10; y: 34; width: parent.width - 20; height: 20
                Rectangle { width: parent.width; height: 3; radius: 1.5; color: theme.t.border
                    Rectangle { width: parent.width * (hc.p.valid === undefined ? 1 : hc.p.valid); height: 3; radius: 1.5; color: theme.t.success } }
                Text { y: 7; text: hc.p.note || ""; color: hc.p.warn ? theme.t.warningText : theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11
                       font.weight: hc.p.warn ? Font.DemiBold : Font.Normal; elide: Text.ElideRight; width: parent.width }
            }
        }
    }

    Item {
        id: corner
        x: 1; y: 1; width: rowNums.width; height: header.height
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
    }

    C.VerticalHeaderView {
        id: rowNums
        syncView: table
        x: 1; anchors.top: header.bottom; anchors.bottom: parent.bottom; anchors.bottomMargin: 1
        width: 52
        clip: true
        delegate: Rectangle {
            required property int row
            required property var display
            implicitWidth: 52; implicitHeight: root.rowH
            color: row === root.selectedRow ? theme.t.selected : theme.t.surface
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
            Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                   text: display; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; font.features: { "tnum": 1 } }
        }
    }

    TableView {
        id: table
        anchors.left: rowNums.right; anchors.top: header.bottom; anchors.right: parent.right; anchors.bottom: parent.bottom
        anchors.margins: 1; anchors.leftMargin: 0; anchors.topMargin: 0
        clip: true
        model: root.model
        boundsBehavior: Flickable.StopAtBounds
        columnWidthProvider: function(c) { return root.widthFor(c) }
        rowHeightProvider: function(r) { return root.rowH }
        C.ScrollBar.vertical: ThinScrollBar {}
        C.ScrollBar.horizontal: ThinScrollBar {}
        delegate: Rectangle {
            id: cell
            required property string display
            required property bool alignRight
            required property string tone
            required property bool highlight
            required property int row
            required property int column
            implicitHeight: root.rowH
            color: row === root.selectedRow ? theme.t.selected : highlight ? Qt.rgba(0, 0, 0, 0) : theme.t.surface
            Rectangle { anchors.fill: parent; visible: cell.highlight && cell.row !== root.selectedRow; color: theme.t.accentSoft; opacity: 0.45 }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.rowLine }
            Text {
                anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 10
                verticalAlignment: Text.AlignVCenter
                horizontalAlignment: cell.alignRight ? Text.AlignRight : Text.AlignLeft
                text: cell.tone === "empty" ? "—" : cell.display
                color: cell.tone === "negative" ? theme.t.dangerText : cell.tone === "empty" ? theme.t.disabled : theme.t.text
                font.family: theme.t.fontUi; font.pixelSize: 12; font.features: { "tnum": 1 }
                elide: Text.ElideRight
            }
            MouseArea { anchors.fill: parent; onClicked: root.selectedRow = cell.row }
        }
    }
}
