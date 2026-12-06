import QtQuick
import QtQuick.Templates as T

// Dropdown / context menu. items: [{key, label, icon, hint, danger, separator, header, disabled}]
// Call openBelow(item) or openAt(x, y) (in the parent's coordinates).
T.Popup {
    id: root
    property var items: []
    property int menuWidth: 240
    property bool searchable: false
    property string filter: ""
    signal triggered(string key, var item)
    width: menuWidth
    padding: 6
    implicitHeight: Math.min(col.implicitHeight + 12 + (searchable ? 40 : 0), 460)
    closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutside
    function openBelow(target) {
        var p = target.mapToItem(root.parent, 0, target.height + 4)
        root.x = Math.min(p.x, root.parent.width - root.width - 8); root.y = p.y; root.filter = ""; root.open()
    }
    function openAt(px, py) { root.x = Math.min(px, root.parent.width - root.width - 8); root.y = py; root.filter = ""; root.open() }
    onOpened: if (searchable) search.forceActiveFocus()
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 90 } }
    background: Item {
        Shadow { anchors.fill: parent; level: 2; radius: theme.t.radiusLg }
        Rectangle { anchors.fill: parent; radius: theme.t.radiusLg; color: theme.t.surface; border.color: theme.t.border }
    }
    contentItem: Column {
        spacing: 4
        Field { id: search; visible: root.searchable; width: parent.width; implicitHeight: 32; leadingIcon: "search"
                placeholderText: "Search"; font.pixelSize: 12; text: root.filter; onTextChanged: root.filter = text }
        Flickable {
            width: parent.width
            height: Math.min(col.implicitHeight, 460 - 12 - (root.searchable ? 40 : 0))
            contentHeight: col.implicitHeight; clip: true; boundsBehavior: Flickable.StopAtBounds
            Column {
                id: col
                width: parent.width
                Repeater {
                    model: root.items
                    Item {
                        id: it
                        required property var modelData
                        readonly property bool matches: root.filter === "" || modelData.separator || modelData.header
                            || (modelData.label || "").toLowerCase().indexOf(root.filter.toLowerCase()) >= 0
                        visible: matches && !(root.filter !== "" && (modelData.separator || modelData.header))
                        width: col.width
                        height: !visible ? 0 : modelData.separator ? 9 : modelData.header ? 28 : 32
                        Rectangle { visible: !!it.modelData.separator; anchors.centerIn: parent; width: parent.width - 8; height: 1; color: theme.t.border }
                        Text { visible: !!it.modelData.header; x: 10; anchors.bottom: parent.bottom; anchors.bottomMargin: 6
                               text: (it.modelData.header || "").toUpperCase(); color: theme.t.text3; font.family: theme.t.fontUi
                               font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.6 }
                        Rectangle {
                            visible: !it.modelData.separator && !it.modelData.header
                            anchors.fill: parent; radius: theme.t.radiusSm
                            color: ma.containsMouse && !it.modelData.disabled ? (it.modelData.danger ? theme.t.dangerSoft : theme.t.hover) : "transparent"
                            Icon { visible: !!it.modelData.icon; x: 10; anchors.verticalCenter: parent.verticalCenter; name: it.modelData.icon || ""; size: 15
                                   color: it.modelData.danger ? theme.t.dangerText : it.modelData.disabled ? theme.t.disabled : theme.t.text2 }
                            Text { x: it.modelData.icon ? 34 : 10; anchors.verticalCenter: parent.verticalCenter
                                   width: parent.width - x - (hintT.visible ? hintT.implicitWidth + 18 : 10); elide: Text.ElideRight
                                   text: it.modelData.label || ""; font.family: theme.t.fontUi; font.pixelSize: 13
                                   color: it.modelData.danger ? theme.t.dangerText : it.modelData.disabled ? theme.t.disabled : theme.t.text }
                            Text { id: hintT; visible: !!it.modelData.hint; anchors.right: parent.right; anchors.rightMargin: 10
                                   anchors.verticalCenter: parent.verticalCenter; text: it.modelData.hint || ""
                                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                            MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                enabled: !it.modelData.disabled
                                onClicked: { root.close(); root.triggered(it.modelData.key || "", it.modelData) } }
                        }
                    }
                }
            }
        }
    }
}
