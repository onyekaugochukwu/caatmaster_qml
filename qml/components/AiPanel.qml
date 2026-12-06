import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C

// AI assistant drawer. Answers from the real data (computed stats and
// read-only SQL); proposes operations and datasets that only change
// anything after the auditor approves.
Item {
    id: root
    property bool shown: false
    signal settingsRequested()
    width: 430
    visible: x < (parent ? parent.width : 0)
    x: shown ? parent.width - width : parent.width
    Behavior on x { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

    Shadow { anchors.fill: parent; level: 3; radius: 0 }
    Rectangle { anchors.fill: parent; color: theme.t.surface }
    Rectangle { width: 1; height: parent.height; color: theme.t.border }

    readonly property var suggestions: backend.hasDataset ? [
        "Summarise " + backend.datasetName + " for me",
        "Which rows look unusual, and why?",
        "Chart the totals by month",
        "Are there duplicate payments?"
    ] : ["What can CaatMaster do?", "How do I import an Excel workbook?", "How does Benford's law testing work?"]

    ColumnLayout {
        anchors.fill: parent; spacing: 0
        // ------------------------------------------------ header
        Item {
            Layout.fillWidth: true; Layout.preferredHeight: 58
            Row { x: 18; anchors.verticalCenter: parent.verticalCenter; spacing: 10
                Rectangle { width: 30; height: 30; radius: 9; color: theme.t.accentSoft; anchors.verticalCenter: parent.verticalCenter
                    Icon { anchors.centerIn: parent; name: "sparkle"; size: 16; color: theme.t.accentText } }
                Column { anchors.verticalCenter: parent.verticalCenter; spacing: 1
                    Text { text: "Assistant"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 15; font.weight: Font.DemiBold }
                    Text { text: backend.aiProviderLabel; color: backend.aiConfigured ? theme.t.text3 : theme.t.warningText; font.family: theme.t.fontUi; font.pixelSize: 11 } } }
            Row { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 2
                Btn { kind: "ghost"; compact: true; iconName: "settings"; implicitWidth: 30; onClicked: root.settingsRequested() }
                Btn { kind: "ghost"; compact: true; iconName: "trash"; implicitWidth: 30; enabled: chatModel.rowCount() > 0 || backend.aiBusy; onClicked: backend.clearAi() }
                Btn { kind: "ghost"; compact: true; iconName: "x"; implicitWidth: 30; onClicked: root.shown = false } }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
        }

        // ------------------------------------------------ not configured
        ColumnLayout {
            visible: !backend.aiConfigured
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 28; spacing: 12
            Item { Layout.fillHeight: true }
            Rectangle { Layout.alignment: Qt.AlignHCenter; width: 52; height: 52; radius: 16; color: theme.t.accentSoft
                Icon { anchors.centerIn: parent; name: "sparkle"; size: 24; color: theme.t.accentText } }
            Text { Layout.alignment: Qt.AlignHCenter; text: "Connect an AI provider"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 18; font.weight: Font.DemiBold }
            Text { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; lineHeight: 1.3
                   text: "Use OpenAI, Claude, Gemini, DeepSeek or OpenRouter with your own key, or a local model through Ollama or LlamaCPP so data never leaves this computer."
                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 }
            Btn { Layout.alignment: Qt.AlignHCenter; text: "Set up a provider"; kind: "primary"; iconName: "settings"; onClicked: root.settingsRequested() }
            Item { Layout.fillHeight: true }
        }

        // ------------------------------------------------ conversation
        ListView {
            id: list
            visible: backend.aiConfigured
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; spacing: 14
            topMargin: 18; bottomMargin: 18
            model: chatModel
            boundsBehavior: Flickable.StopAtBounds
            C.ScrollBar.vertical: ThinScrollBar {}
            property bool follow: true
            onMovementEnded: follow = atYEnd
            onCountChanged: follow = true
            onContentHeightChanged: if (follow) Qt.callLater(function() { list.positionViewAtEnd() })
            header: Item {
                width: list.width; height: list.count === 0 ? intro.implicitHeight + 10 : 0; visible: list.count === 0
                Column {
                    id: intro; x: 18; width: parent.width - 36; spacing: 12
                    Text { width: parent.width; wrapMode: Text.Wrap; lineHeight: 1.3; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13
                           text: backend.hasProject ? "Ask about any dataset in " + backend.projectName + ". Answers use the real figures; anything that would change your data is shown to you first."
                                                    : "Ask how to do something in CaatMaster, or open a project to ask about its data." }
                    Repeater {
                        model: root.suggestions
                        Rectangle {
                            required property string modelData
                            width: Math.min(parent.width, st.implicitWidth + 28); height: 34; radius: 17
                            color: sm.containsMouse ? theme.t.hover : "transparent"; border.color: theme.t.border
                            Text { id: st; anchors.centerIn: parent; text: modelData; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12 }
                            MouseArea { id: sm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: backend.sendAi(modelData) }
                        }
                    }
                }
            }
            delegate: Item {
                id: msg
                required property string id
                required property string role
                required property string kind
                required property string text
                required property string opName
                required property string image
                required property string sql
                required property string name
                required property string rows
                required property string status
                width: list.width
                height: body.implicitHeight

                // user bubble
                Rectangle {
                    visible: msg.role === "user"
                    anchors.right: parent.right; anchors.rightMargin: 18
                    width: Math.min(ut.implicitWidth + 28, parent.width * 0.8); height: ut.implicitHeight + 20
                    radius: 14; color: theme.t.accent
                    Text { id: ut; x: 14; y: 10; width: Math.min(implicitWidth, msg.width * 0.8 - 28); text: msg.text; wrapMode: Text.Wrap
                           color: theme.t.onAccent; font.family: theme.t.fontUi; font.pixelSize: 13 }
                }
                Column {
                    id: body
                    x: 18; width: parent.width - 36; spacing: 10
                    Item { visible: msg.role === "user"; width: 1; height: ut.implicitHeight + 20 }

                    // typing indicator
                    Row {
                        visible: msg.kind === "typing"; spacing: 5; height: 24
                        Repeater { model: 3
                            Rectangle { required property int index; width: 7; height: 7; radius: 4; color: theme.t.text3; anchors.verticalCenter: parent.verticalCenter
                                SequentialAnimation on opacity { running: msg.kind === "typing"; loops: Animation.Infinite
                                    PauseAnimation { duration: index * 160 }
                                    NumberAnimation { from: 0.25; to: 1; duration: 320 } NumberAnimation { from: 1; to: 0.25; duration: 320 }
                                    PauseAnimation { duration: (2 - index) * 160 } } } }
                        Text { text: "  Working with your data…"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                    }
                    // assistant text (markdown)
                    Text {
                        visible: msg.role === "assistant" && msg.kind !== "typing" && msg.text !== ""
                        width: parent.width; wrapMode: Text.Wrap; textFormat: Text.MarkdownText; lineHeight: 1.25
                        text: msg.text; color: msg.kind === "error" ? theme.t.dangerText : theme.t.text
                        font.family: theme.t.fontUi; font.pixelSize: 13
                        onLinkActivated: function(l) { Qt.openUrlExternally(l) }
                    }
                    // query used
                    Rectangle {
                        visible: msg.kind === "text" && msg.sql !== ""
                        width: parent.width; height: qsql.implicitHeight + 16; radius: theme.t.radiusMd; color: theme.t.surface2; border.color: theme.t.border
                        Text { id: qsql; x: 10; y: 8; width: parent.width - 20; text: msg.sql; wrapMode: Text.Wrap; color: theme.t.text2
                               font.family: theme.t.fontMono; font.pixelSize: 11; maximumLineCount: 6; elide: Text.ElideRight }
                    }
                    // chart
                    Rectangle {
                        visible: msg.kind === "chart"
                        width: parent.width; height: visible ? width * 0.58 : 0; radius: theme.t.radiusMd; color: "#ffffff"; border.color: theme.t.border; clip: true
                        Image { anchors.fill: parent; anchors.margins: 6; source: msg.image; fillMode: Image.PreserveAspectFit; smooth: true; mipmap: true }
                    }
                    // proposal card
                    Rectangle {
                        visible: msg.kind === "operation" || msg.kind === "dataset"
                        width: parent.width; height: visible ? pc.implicitHeight + 28 : 0; radius: theme.t.radiusLg
                        color: theme.t.surface; border.color: msg.status === "pending" ? theme.t.accent : theme.t.border
                        Column {
                            id: pc; x: 14; y: 14; width: parent.width - 28; spacing: 10
                            Row { spacing: 8
                                Chip { text: msg.kind === "operation" ? "Proposed step" : "Proposed dataset"; tone: "accent"; iconName: msg.kind === "operation" ? "layers" : "table" }
                                Chip { visible: msg.status !== "pending"; text: msg.status === "applied" ? "Applied" : "Dismissed"; tone: msg.status === "applied" ? "success" : "neutral" } }
                            Text { text: msg.kind === "operation" ? msg.opName : msg.name; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { width: parent.width; wrapMode: Text.Wrap; text: msg.kind === "operation" ? msg.sql : msg.rows
                                   color: theme.t.text2; font.family: msg.kind === "operation" ? theme.t.fontUi : theme.t.fontUi; font.pixelSize: 12 }
                            Rectangle { visible: msg.kind === "dataset"; width: parent.width; height: visible ? dsql.implicitHeight + 14 : 0; radius: theme.t.radiusSm; color: theme.t.surface2
                                Text { id: dsql; x: 8; y: 7; width: parent.width - 16; wrapMode: Text.Wrap; text: msg.sql; color: theme.t.text2
                                       font.family: theme.t.fontMono; font.pixelSize: 11; maximumLineCount: 5; elide: Text.ElideRight } }
                            Row { visible: msg.status === "pending"; spacing: 8
                                Btn { text: msg.kind === "operation" ? "Review & apply" : "Create dataset"; kind: "primary"; compact: true; iconName: "check"
                                      onClicked: backend.reviewAiProposal(msg.id) }
                                Btn { text: "Dismiss"; compact: true; onClicked: backend.markAiProposal(msg.id, false) } }
                        }
                    }
                }
            }
        }

        // ------------------------------------------------ composer
        Rectangle {
            visible: backend.aiConfigured
            Layout.fillWidth: true; Layout.margins: 14; Layout.topMargin: 4
            Layout.preferredHeight: Math.min(160, input.implicitHeight + 52)
            radius: theme.t.radiusLg; color: theme.t.surface
            border.color: input.activeFocus ? theme.t.accent : theme.t.borderStrong
            C.ScrollView {
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: sendRow.top
                anchors.margins: 4
                C.TextArea {
                    id: input
                    wrapMode: TextEdit.Wrap; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13
                    placeholderText: backend.aiBusy ? "Working…" : "Ask about your data"; placeholderTextColor: theme.t.text3
                    background: null; selectByMouse: true
                    Keys.onReturnPressed: function(e) {
                        if (e.modifiers & Qt.ShiftModifier) { e.accepted = false; return }
                        backend.sendAi(input.text); input.text = ""
                    }
                }
            }
            Row {
                id: sendRow
                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 8
                height: 30
                Text { width: parent.width - 36; anchors.verticalCenter: parent.verticalCenter; leftPadding: 6
                       text: backend.hasProject ? "Sees all " + backend.datasetCount + " datasets · changes need your approval" : "No project open"
                       color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; elide: Text.ElideRight }
                Btn { width: 30; height: 30; kind: backend.aiBusy ? "secondary" : "primary"; iconName: backend.aiBusy ? "square" : "send"; compact: true
                      enabled: backend.aiBusy || input.text.trim() !== ""
                      onClicked: { if (backend.aiBusy) backend.cancelAi(); else { backend.sendAi(input.text); input.text = "" } } }
            }
        }
    }
}
