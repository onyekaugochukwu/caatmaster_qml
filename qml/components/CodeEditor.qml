import QtQuick
import QtQuick.Controls.Basic as C

// Code editor: line-number gutter, current-line highlight, monospace text,
// syntax highlighting attached from Python (QSyntaxHighlighter).
Rectangle {
    id: root
    property alias text: edit.text
    property alias textEdit: edit
    property string placeholder: ""
    function insertText(t) { edit.insert(edit.cursorPosition, t); edit.forceActiveFocus() }
    color: theme.t.surface
    radius: theme.t.radiusMd
    border.color: edit.activeFocus ? theme.t.accent : theme.t.border
    clip: true
    FontMetrics { id: fm; font: edit.font }
    readonly property real lineH: fm.lineSpacing

    Rectangle {   // gutter
        id: gutter
        width: 48; height: parent.height - 2; x: 1; y: 1
        color: theme.t.surface2
        radius: root.radius
        Rectangle { anchors.right: parent.right; width: root.radius; height: parent.height; color: theme.t.surface2 }
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.rowLine }
        Column {
            y: 12 - flick.contentY
            width: parent.width
            Repeater {
                model: Math.max(edit.lineCount, 12)
                Text {
                    required property int index
                    width: gutter.width - 12; height: root.lineH
                    horizontalAlignment: Text.AlignRight; verticalAlignment: Text.AlignVCenter
                    text: index + 1
                    color: Math.floor((edit.cursorRectangle.y) / root.lineH) === index && edit.activeFocus ? theme.t.text : theme.t.gutter
                    font.family: theme.t.fontMono; font.pixelSize: 12
                }
            }
        }
    }
    Rectangle {   // current line
        visible: edit.activeFocus || screenshotMode
        x: gutter.width + 1; width: parent.width - gutter.width - 2
        y: 12 + edit.cursorRectangle.y - flick.contentY; height: root.lineH
        color: theme.t.currentLine
    }
    Flickable {
        id: flick
        anchors.fill: parent; anchors.leftMargin: gutter.width + 12; anchors.topMargin: 12; anchors.rightMargin: 8
        contentWidth: edit.paintedWidth + 20; contentHeight: edit.paintedHeight + 20
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        C.ScrollBar.vertical: ThinScrollBar {}
        function ensureVisible(r) {
            if (contentY >= r.y) contentY = r.y
            else if (contentY + height <= r.y + r.height) contentY = r.y + r.height - height
        }
        TextEdit {
            id: edit
            width: Math.max(flick.width, paintedWidth)
            color: theme.t.text
            selectionColor: theme.t.accentSoft
            selectedTextColor: theme.t.text
            font.family: theme.t.fontMono
            font.features: { "liga": 0, "calt": 0 }
            font.pixelSize: 13
            selectByMouse: true
            persistentSelection: true
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.NoWrap
            tabStopDistance: fm.averageCharacterWidth * 4
            onCursorRectangleChanged: flick.ensureVisible(cursorRectangle)
            Component.onCompleted: backend.attachSqlHighlighter(edit.textDocument)
            Text { visible: edit.length === 0; text: root.placeholder; color: theme.t.text3; font: edit.font }
        }
    }
}
