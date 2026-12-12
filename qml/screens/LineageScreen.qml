import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// Lineage: every dataset in the project, sources on the left and what's
// made from them to the right, with row counts, when each was last read or
// rebuilt, and which ones are out of date.
Item {
    id: root
    signal openDataset(string id)
    readonly property var g: backend.lineage
    readonly property int nodeW: 236
    readonly property int nodeH: 104
    readonly property int colGap: 72
    readonly property int rowGap: 18
    function nx(n) { return 24 + n.col * (nodeW + colGap) }
    function ny(n) { return 20 + n.row * (nodeH + rowGap) }
    function node(id) { for (var i = 0; i < g.nodes.length; i++) if (g.nodes[i].id === id) return g.nodes[i]; return null }
    function kindLabel(k) { return k === "input" ? "Source" : k === "derived" ? "Rebuilt from parents" : "Snapshot" }

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 20; spacing: 14
        RowLayout { Layout.fillWidth: true; spacing: 10
            ColumnLayout { spacing: 4
                Text { text: "Lineage"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 22; font.weight: Font.DemiBold }
                Text { text: "Where each dataset comes from. Refreshing a source rebuilds everything to its right; snapshots stay as they are."
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } }
            Item { Layout.fillWidth: true }
            Btn { visible: backend.staleCount > 0; text: "Update " + backend.staleCount + " out of date"; iconName: "refresh"
                  onClicked: backend.updateStale() }
            Btn { text: "Refresh everything"; kind: "primary"; iconName: "refresh"; enabled: backend.hasProject; onClicked: backend.refreshAll() }
        }
        Row { spacing: 16
            Repeater { model: [["Source", "table", "outline"], ["Rebuilt from parents", "derived", "accent"], ["Snapshot", "pin", "neutral"], ["Out of date", "alert", "warning"]]
                Row { required property var modelData; spacing: 6
                    Icon { name: modelData[1]; size: 13; color: modelData[2] === "warning" ? theme.t.warningText : modelData[2] === "accent" ? theme.t.accentText : theme.t.text2; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: modelData[0]; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } } } }

        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true
            color: theme.t.surface; radius: theme.t.radiusLg; border.color: theme.t.border; clip: true
            Text { visible: !root.g.nodes || root.g.nodes.length === 0; anchors.centerIn: parent
                   text: root.g.error ? root.g.error : "Import data to see where each dataset comes from"
                   color: root.g.error ? theme.t.dangerText : theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
            Flickable {
                id: flick
                anchors.fill: parent; anchors.margins: 1
                contentWidth: Math.max(width, 48 + (root.g.columns || 0) * (root.nodeW + root.colGap))
                contentHeight: Math.max(height, 40 + (root.g.maxRows || 0) * (root.nodeH + root.rowGap))
                boundsBehavior: Flickable.StopAtBounds; clip: true
                C.ScrollBar.vertical: ThinScrollBar {}
                C.ScrollBar.horizontal: ThinScrollBar {}

                Canvas {
                    id: edges
                    width: flick.contentWidth; height: flick.contentHeight
                    property var data: root.g
                    onDataChanged: requestPaint()
                    Connections { target: theme; function onChanged() { edges.requestPaint() } }
                    onPaint: {
                        var ctx = getContext("2d"); ctx.reset()
                        if (!root.g.edges) return
                        ctx.lineWidth = 1.5
                        for (var i = 0; i < root.g.edges.length; i++) {
                            var e = root.g.edges[i], a = root.node(e.from), b = root.node(e.to)
                            if (!a || !b) continue
                            var x1 = root.nx(a) + root.nodeW, y1 = root.ny(a) + root.nodeH / 2
                            var x2 = root.nx(b), y2 = root.ny(b) + root.nodeH / 2
                            ctx.strokeStyle = b.stale ? theme.t.warning : theme.t.borderStrong
                            ctx.beginPath(); ctx.moveTo(x1, y1)
                            var mx = (x1 + x2) / 2
                            ctx.bezierCurveTo(mx, y1, mx, y2, x2 - 6, y2); ctx.stroke()
                            ctx.fillStyle = ctx.strokeStyle
                            ctx.beginPath(); ctx.moveTo(x2, y2); ctx.lineTo(x2 - 7, y2 - 4); ctx.lineTo(x2 - 7, y2 + 4); ctx.closePath(); ctx.fill()
                        }
                    }
                }

                Repeater {
                    model: root.g.nodes || []
                    Rectangle {
                        id: card
                        required property var modelData
                        x: root.nx(modelData); y: root.ny(modelData); width: root.nodeW; height: root.nodeH
                        radius: theme.t.radiusMd
                        color: modelData.active ? theme.t.accentSoft : cma.containsMouse ? theme.t.hover : theme.t.surface
                        border.width: modelData.active || modelData.stale ? 1.5 : 1
                        border.color: modelData.stale ? theme.t.warning : modelData.active ? theme.t.accent : theme.t.borderStrong
                        Column { x: 12; y: 10; width: parent.width - 24; spacing: 4
                            Row { spacing: 7; width: parent.width
                                Icon { name: card.modelData.kind === "input" ? "table" : card.modelData.kind === "derived" ? "derived" : "pin"
                                       size: 14; color: card.modelData.kind === "derived" ? theme.t.accentText : theme.t.text2; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: card.modelData.name; width: parent.width - 60; elide: Text.ElideRight; color: theme.t.text
                                       font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: card.modelData.rows; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; anchors.verticalCenter: parent.verticalCenter } }
                            Text { text: card.modelData.source + (card.modelData.steps ? " · " + card.modelData.steps + (card.modelData.steps === 1 ? " step" : " steps") : "")
                                   width: parent.width; elide: Text.ElideRight; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                            Text { text: card.modelData.stale ? "Out of date: a parent has changed"
                                         : card.modelData.completeness !== "" ? card.modelData.completeness
                                         : root.kindLabel(card.modelData.kind)
                                   width: parent.width; elide: Text.ElideRight; font.family: theme.t.fontUi; font.pixelSize: 11
                                   color: card.modelData.stale ? theme.t.warningText : theme.t.text3; font.weight: card.modelData.stale ? Font.DemiBold : Font.Normal }
                            Text { text: card.modelData.when !== "" ? (card.modelData.kind === "input" ? "Read " : card.modelData.kind === "derived" ? "Built " : "Saved ") + card.modelData.when : ""
                                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                        }
                        MouseArea { id: cma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: root.openDataset(card.modelData.id) }
                    }
                }
            }
        }
    }
}
