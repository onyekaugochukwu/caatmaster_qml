import QtQuick

// Paired bars (actual vs expected) with an axis: used for Benford digits
// and any actual-vs-expected distribution.
Item {
    id: root
    property var labels: []
    property var actual: []
    property var expected: []
    property string unit: "%"
    property string actualLabel: "Actual"
    property string expectedLabel: "Expected"
    implicitHeight: 240
    readonly property real maxV: { var m = 0; for (var i = 0; i < actual.length; i++) m = Math.max(m, actual[i], expected[i] || 0); return m * 1.12 || 1 }
    readonly property real plotH: height - 46
    readonly property real step: labels.length ? (width - 40) / labels.length : 0

    Row { anchors.right: parent.right; spacing: 14
        Row { spacing: 6; Rectangle { width: 10; height: 10; radius: 2; color: theme.t.accent; anchors.verticalCenter: parent.verticalCenter }
              Text { text: root.actualLabel; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11 } }
        Row { spacing: 6; Rectangle { width: 14; height: 2; color: theme.t.warning; anchors.verticalCenter: parent.verticalCenter }
              Text { text: root.expectedLabel; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11 } } }
    Item {
        id: plot
        x: 40; y: 22; width: parent.width - 40; height: root.plotH
        Repeater {   // gridlines
            model: 5
            Item {
                required property int index
                y: plot.height - plot.height * index / 4; width: plot.width
                Rectangle { width: parent.width; height: 1; color: theme.t.rowLine }
                Text { x: -36; y: -7; width: 30; horizontalAlignment: Text.AlignRight; text: (root.maxV * index / 4).toFixed(0) + root.unit
                       color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 10 }
            }
        }
        Repeater {
            model: root.labels.length
            Item {
                required property int index
                x: index * root.step; width: root.step; height: plot.height
                readonly property real a: root.actual[index] || 0
                readonly property real e: root.expected[index] || 0
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter; width: Math.max(6, root.step * 0.55)
                    height: plot.height * parent.a / root.maxV; y: plot.height - height; radius: 3
                    color: Math.abs(parent.a - parent.e) > Math.max(1.5, parent.e * 0.25) ? theme.t.danger : theme.t.accent
                    opacity: bma.containsMouse ? 1 : 0.9
                }
                Rectangle {   // expected marker
                    anchors.horizontalCenter: parent.horizontalCenter; width: root.step * 0.8; height: 2; radius: 1
                    y: plot.height - plot.height * parent.e / root.maxV; color: theme.t.warning
                }
                Text { anchors.horizontalCenter: parent.horizontalCenter; y: plot.height + 6; text: root.labels[index]
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11 }
                MouseArea { id: bma; anchors.fill: parent; hoverEnabled: true }
                Rectangle {
                    visible: bma.containsMouse; z: 5
                    x: Math.min(parent.width / 2, plot.width - parent.x - width); y: Math.max(0, plot.height - plot.height * Math.max(parent.a, parent.e) / root.maxV - height - 6)
                    width: tip.implicitWidth + 16; height: tip.implicitHeight + 10; radius: 6; color: theme.t.dark ? "#e8eaed" : "#15181c"
                    Text { id: tip; x: 8; y: 5; color: theme.t.dark ? "#15181c" : "#ffffff"; font.family: theme.t.fontUi; font.pixelSize: 11
                           text: root.labels[index] + "   actual " + parent.parent.a.toFixed(1) + root.unit + " · expected " + parent.parent.e.toFixed(1) + root.unit }
                }
            }
        }
    }
}
