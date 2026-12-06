import QtQuick
import QtQuick.Layouts
import "../components"

// Choose and configure the AI provider. Keys are stored by the engine
// (OS keyring when available, otherwise encrypted on disk).
Modal {
    id: root
    width: 820; height: 560
    title: "AI providers"
    subtitle: "Keys stay on this computer"
    iconName: "sparkle"
    property int sel: 0
    readonly property var p: backend.aiProviders[sel] || ({})
    onOpened: { var ps = backend.aiProviders; for (var i = 0; i < ps.length; i++) if (ps[i].isDefault) { sel = i; break }; load() }
    onSelChanged: load()
    function load() { key.text = ""; model.editText = p.model || ""; url.text = p.baseUrl || ""; makeDefault.checked = !!p.isDefault || !backend.aiConfigured }
    footer: [
        Btn { text: "Close"; onClicked: root.close() },
        Btn { text: "Save provider"; kind: "primary"; iconName: "check"
              enabled: !root.p.needsKey || root.p.hasKey || key.text.trim() !== ""
              onClicked: backend.saveAiProvider(root.p.key, key.text.trim(), model.editText.trim(), url.text.trim(), makeDefault.checked) }
    ]
    RowLayout {
        anchors.fill: parent; spacing: 0
        ListView {
            Layout.preferredWidth: 250; Layout.fillHeight: true; Layout.margins: 12
            model: backend.aiProviders; spacing: 2; clip: true
            delegate: Rectangle {
                required property var modelData
                required property int index
                width: ListView.view.width; height: 42; radius: theme.t.radiusMd
                color: index === root.sel ? theme.t.accentSoft : pm.containsMouse ? theme.t.hover : "transparent"
                Column { x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 2
                    Text { text: modelData.label; color: index === root.sel ? theme.t.accentText : theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13
                           font.weight: index === root.sel ? Font.DemiBold : Font.Normal }
                    Text { text: modelData.local ? "Runs on this computer" : "Cloud · your API key"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 } }
                Chip { visible: modelData.configured; anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter
                       text: modelData.isDefault ? "Default" : "Ready"; tone: modelData.isDefault ? "accent" : "success" }
                MouseArea { id: pm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.sel = index }
            }
        }
        Rectangle { Layout.preferredWidth: 1; Layout.fillHeight: true; color: theme.t.border }
        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 24; spacing: 8
            Text { text: root.p.label || ""; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 17; font.weight: Font.DemiBold }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12
                   text: root.p.local ? "Runs a model on your own machine. Start the server first (Ollama: ollama serve), then pick the model you've pulled. No data leaves this computer."
                                      : "Dataset summaries and query results you ask about are sent to this provider. Prompts and responses are logged locally for review." }
            Item { implicitHeight: 6 }
            Text { visible: !!root.p.needsKey; text: "API key"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Field { id: key; visible: !!root.p.needsKey; Layout.fillWidth: true; echoMode: TextInput.Password; mono: true
                    placeholderText: root.p.hasKey ? "Saved · leave blank to keep it" : "Paste your key" }
            Item { implicitHeight: 4 }
            Text { text: "Model"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Field { id: model; Layout.fillWidth: true; rightPadding: 34
                property alias editText: model.text
                Btn { kind: "ghost"; compact: true; iconName: "chevron-down"; implicitWidth: 26; implicitHeight: 26
                      anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter
                      onClicked: { modelMenu.items = (root.p.models || []).map(function(m) { return { key: m, label: m } }); modelMenu.openBelow(model) } } }
            MenuPopup { id: modelMenu; menuWidth: 300; onTriggered: function(k) { model.text = k } }
            Item { implicitHeight: 4 }
            Text { text: "Server address"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Field { id: url; Layout.fillWidth: true; mono: true; font.pixelSize: 12 }
            Item { implicitHeight: 6 }
            CheckBox { id: makeDefault; text: "Use for the assistant"; description: "Only one provider answers at a time" }
            Item { Layout.fillHeight: true }
            Btn { visible: !!root.p.configured; kind: "ghost"; compact: true; text: "Remove this provider"; iconName: "trash"
                  onClicked: backend.removeAiProvider(root.p.key) }
        }
    }
}
