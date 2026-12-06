import QtQuick

// Bars from a list of 0..1 values.
Row {
    id: root
    property var values: []
    property color barColor: theme.t.accentSoft
    property color highlightColor: theme.t.accent
    property int highlightIndex: -1
    spacing: 3
    Repeater {
        model: root.values
        Rectangle {
            required property int index
            required property var modelData
            width: (root.width - root.spacing * (root.values.length - 1)) / Math.max(1, root.values.length)
            height: Math.max(2, root.height * modelData)
            y: root.height - height
            radius: 2
            color: index === root.highlightIndex ? root.highlightColor : root.barColor
        }
    }
}
