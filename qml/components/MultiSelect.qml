import QtQuick
import QtQuick.Templates as T

// Multi-value picker (columns, datasets, options): chips in a box, a
// searchable checklist popup. value: array of strings.
Rectangle {
    id: root
    property var options: []
    property var value: []
    property string placeholder: "Choose…"
    signal edited()
    implicitWidth: 260
    implicitHeight: Math.max(34, flow.implicitHeight + 10)
    radius: theme.t.radiusMd
    color: theme.t.surface
    border.color: pop.visible ? theme.t.accent : ma.containsMouse ? theme.t.text3 : theme.t.borderStrong
    function toggle(v) {
        var a = root.value.slice(); var i = a.indexOf(v)
        if (i >= 0) a.splice(i, 1); else a.push(v)
        root.value = a; root.edited()
    }
    MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: pop.open() }
    Flow {
        id: flow
        x: 6; y: 5; width: parent.width - 34; spacing: 4
        Text { visible: root.value.length === 0; text: root.placeholder; color: theme.t.text3; font.family: theme.t.fontUi
               font.pixelSize: 13; height: 24; verticalAlignment: Text.AlignVCenter; leftPadding: 4 }
        Repeater {
            model: root.value
            Rectangle {
                required property string modelData
                height: 24; width: ct.implicitWidth + 30; radius: 6; color: theme.t.accentSoft
                Text { id: ct; x: 8; anchors.verticalCenter: parent.verticalCenter; text: modelData; color: theme.t.accentText
                       font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium }
                Icon { anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter
                       name: "x"; size: 11; color: theme.t.accentText; stroke: 2.4
                       MouseArea { anchors.fill: parent; anchors.margins: -4; cursorShape: Qt.PointingHandCursor; onClicked: root.toggle(modelData) } }
            }
        }
    }
    Icon { name: "chevron-down"; size: 14; color: theme.t.text3; stroke: 2.2; anchors.right: parent.right; anchors.rightMargin: 10; y: 10 }

    T.Popup {
        id: pop
        y: root.height + 4; width: Math.max(root.width, 220)
        padding: 6
        implicitHeight: Math.min(330, list.contentHeight + 60)
        onOpened: { q.text = ""; q.forceActiveFocus() }
        background: Item {
            Shadow { anchors.fill: parent; level: 2; radius: theme.t.radiusLg }
            Rectangle { anchors.fill: parent; radius: theme.t.radiusLg; color: theme.t.surface; border.color: theme.t.border }
        }
        contentItem: Column {
            spacing: 6
            Row { spacing: 6; width: parent.width
                Field { id: q; width: parent.width - 98; implicitHeight: 30; leadingIcon: "search"; placeholderText: "Search"; font.pixelSize: 12 }
                Btn { kind: "ghost"; compact: true; text: "All"; width: 44
                      onClicked: { root.value = root.options.filter(function(o){ return q.text === "" || o.toLowerCase().indexOf(q.text.toLowerCase()) >= 0 }); root.edited() } }
                Btn { kind: "ghost"; compact: true; text: "None"; width: 46; onClicked: { root.value = []; root.edited() } } }
            ListView {
                id: list
                width: parent.width; height: Math.min(contentHeight, 270); clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: root.options.filter(function(o){ return q.text === "" || String(o).toLowerCase().indexOf(q.text.toLowerCase()) >= 0 })
                delegate: Rectangle {
                    required property string modelData
                    width: list.width; height: 30; radius: theme.t.radiusSm
                    color: dm.containsMouse ? theme.t.hover : "transparent"
                    CheckBox { x: 8; anchors.verticalCenter: parent.verticalCenter; text: modelData
                               checked: root.value.indexOf(modelData) >= 0; enabled: false; opacity: 1 }
                    MouseArea { id: dm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.toggle(modelData) }
                }
            }
        }
    }
}
