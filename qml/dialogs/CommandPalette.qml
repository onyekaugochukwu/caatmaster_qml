import QtQuick
import QtQuick.Templates as T
import "../components"

// Ctrl K: one search box for every operation, dataset, screen and command.
T.Popup {
    id: root
    signal command(string kind, string key)
    width: 640; height: Math.min(520, 70 + list.contentHeight + 12)
    x: (parent.width - width) / 2; y: 90
    modal: true; dim: true; padding: 0
    closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutside
    T.Overlay.modal: Rectangle { color: theme.t.scrim }
    property var actions: [
        { kind: "action", key: "import", label: "Import data…", icon: "upload", hint: "Ctrl I", group: "Commands" },
        { kind: "action", key: "refreshAll", label: "Refresh everything (re-read sources, rebuild datasets)", icon: "refresh", group: "Commands" },
        { kind: "action", key: "updateStale", label: "Update out-of-date datasets", icon: "refresh", group: "Commands" },
        { kind: "screen", key: "lineage", label: "Lineage", icon: "lineage", group: "Go to" },
        { kind: "action", key: "save", label: "Save project", icon: "save", hint: "Ctrl S", group: "Commands" },
        { kind: "action", key: "saveAs", label: "Save project as…", icon: "save", group: "Commands" },
        { kind: "action", key: "open", label: "Open project…", icon: "folder-open", hint: "Ctrl O", group: "Commands" },
        { kind: "action", key: "new", label: "New project…", icon: "plus", group: "Commands" },
        { kind: "action", key: "undo", label: "Undo last step", icon: "undo", hint: "Ctrl Z", group: "Commands" },
        { kind: "screen", key: "home", label: "Go to Home", icon: "home", group: "Go to" },
        { kind: "screen", key: "workspace", label: "Go to Data", icon: "database", group: "Go to" },
        { kind: "screen", key: "sql", label: "Go to SQL", icon: "code", group: "Go to" }
    ]
    function results() {
        var q = field.text.toLowerCase().trim()
        var out = []
        function match(s) { return q === "" || s.toLowerCase().indexOf(q) >= 0 }
        var ds = backend.datasetNames
        for (var d = 0; d < ds.length; d++) if (match(ds[d].name)) out.push({ kind: "dataset", key: ds[d].id, label: ds[d].name, icon: "table", hint: ds[d].rows + " rows", group: "Datasets" })
        for (var a = 0; a < actions.length; a++) if (match(actions[a].label)) out.push(actions[a])
        var ops = backend.operations
        var n = 0
        for (var o = 0; o < ops.length; o++) {
            var op = ops[o]
            if (match(op.name) || (q.length > 2 && match(op.description)) || match(op.categoryLabel)) {
                out.push({ kind: "op", key: op.id, label: op.name, icon: op.icon, hint: op.categoryLabel, group: "Operations" }); n++
                if (q === "" && n >= 8) break
            }
        }
        var th = theme.names
        for (var t = 0; t < th.length; t++) if (q.length > 1 && match("theme " + th[t].label)) out.push({ kind: "theme", key: th[t].key, label: "Theme: " + th[t].label, icon: theme.t.dark ? "moon" : "sun", group: "Appearance" })
        return out
    }
    onOpened: { field.text = ""; field.forceActiveFocus(); list.currentIndex = 0 }
    function run(item) { if (!item) return; root.close(); root.command(item.kind, item.key) }
    background: Item {
        Shadow { anchors.fill: parent; level: 3; radius: 14 }
        Rectangle { anchors.fill: parent; radius: 14; color: theme.t.surface; border.color: theme.t.border }
    }
    contentItem: Item {
        Item {
            id: top; width: parent.width; height: 58
            Icon { x: 20; anchors.verticalCenter: parent.verticalCenter; name: "search"; size: 18; color: theme.t.text3 }
            T.TextField {
                id: field
                x: 50; width: parent.width - 110; anchors.verticalCenter: parent.verticalCenter
                color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 16
                background: null
                Text { anchors.verticalCenter: parent.verticalCenter; visible: field.length === 0; text: "Search operations, datasets and commands"
                       color: theme.t.text3; font: field.font }
                onTextChanged: list.currentIndex = 0
                Keys.onDownPressed: list.currentIndex = Math.min(list.count - 1, list.currentIndex + 1)
                Keys.onUpPressed: list.currentIndex = Math.max(0, list.currentIndex - 1)
                Keys.onReturnPressed: root.run(list.model[list.currentIndex])
                Keys.onEnterPressed: root.run(list.model[list.currentIndex])
            }
            Kbd { text: "Esc"; anchors.right: parent.right; anchors.rightMargin: 18; anchors.verticalCenter: parent.verticalCenter }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
        }
        ListView {
            id: list
            anchors.top: top.bottom; anchors.bottom: parent.bottom; width: parent.width
            anchors.topMargin: 6; anchors.bottomMargin: 6
            clip: true; boundsBehavior: Flickable.StopAtBounds
            model: { field.text; return root.visible ? root.results() : [] }
            section.property: "group"
            section.delegate: Text { required property string section; x: 20; height: 28; verticalAlignment: Text.AlignBottom; bottomPadding: 6
                text: section.toUpperCase(); color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.6 }
            highlightMoveDuration: 0
            delegate: Rectangle {
                required property var modelData
                required property int index
                x: 8; width: list.width - 16; height: 38; radius: theme.t.radiusMd
                color: ListView.isCurrentItem ? theme.t.accentSoft : dm.containsMouse ? theme.t.hover : "transparent"
                Icon { x: 12; anchors.verticalCenter: parent.verticalCenter; name: modelData.icon; size: 16
                       color: parent.ListView.isCurrentItem ? theme.t.accentText : theme.t.text2 }
                Text { x: 40; anchors.verticalCenter: parent.verticalCenter; text: modelData.label; color: theme.t.text
                       font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: parent.ListView.isCurrentItem ? Font.DemiBold : Font.Normal }
                Text { anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
                       text: modelData.hint || ""; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                MouseArea { id: dm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: root.run(modelData) }
            }
        }
    }
}
