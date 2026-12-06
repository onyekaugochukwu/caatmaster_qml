import QtQuick

// Theme-coloured stroke icon from the Python icon provider.
Image {
    id: root
    property string name: "square"
    property color color: theme.t.text2
    property int size: 16
    property real stroke: 1.8
    width: size; height: size
    sourceSize.width: size * 2
    sourceSize.height: size * 2
    smooth: true
    source: "image://icon/" + name + "?color=" + encodeURIComponent(color.toString()) + "&w=" + stroke
}
