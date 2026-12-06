import QtQuick
import QtQuick.Templates as T

T.ComboBox {
    id: control
    property string hint: ""      // secondary text shown after the value, e.g. a type
    implicitHeight: 34
    implicitWidth: 220
    leftPadding: 10
    rightPadding: 30
    hoverEnabled: true
    font.family: theme.t.fontUi
    font.pixelSize: 13

    delegate: T.ItemDelegate {
        required property var modelData
        required property int index
        width: ListView.view.width
        implicitHeight: 32
        hoverEnabled: true
        highlighted: control.highlightedIndex === index
        contentItem: Row {
            spacing: 8
            leftPadding: 10
            Text { text: control.textRole ? modelData[control.textRole] : modelData; color: theme.t.text
                   font.family: theme.t.fontUi; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter
                   font.weight: index === control.currentIndex ? Font.DemiBold : Font.Normal }
        }
        background: Rectangle { radius: theme.t.radiusSm; color: highlighted ? theme.t.hover : "transparent"
            Icon { visible: index === control.currentIndex; name: "check"; size: 13; color: theme.t.accent; stroke: 2.4
                   anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter } }
    }
    indicator: Icon { name: "chevron-down"; size: 14; color: theme.t.text3; stroke: 2.2
                      x: control.width - width - 10; y: (control.height - height) / 2 }
    contentItem: Row {
        spacing: 8
        Text { text: control.displayText; color: theme.t.text; font: control.font; anchors.verticalCenter: parent.verticalCenter
               elide: Text.ElideRight }
        Text { visible: control.hint !== ""; text: control.hint; color: theme.t.text3; font.family: theme.t.fontUi
               font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
    }
    background: Rectangle {
        radius: theme.t.radiusMd
        color: theme.t.surface
        border.width: 1
        border.color: control.visualFocus || control.popup.visible ? theme.t.accent : control.hovered ? theme.t.text3 : theme.t.borderStrong
    }
    popup: T.Popup {
        y: control.height + 4
        width: control.width
        implicitHeight: Math.min(contentItem.implicitHeight + 12, 320)
        padding: 6
        contentItem: ListView { clip: true; implicitHeight: contentHeight; model: control.delegateModel; currentIndex: control.highlightedIndex }
        background: Item {
            Shadow { anchors.fill: parent; level: 2; radius: theme.t.radiusLg }
            Rectangle { anchors.fill: parent; radius: theme.t.radiusLg; color: theme.t.surface; border.color: theme.t.border }
        }
    }
}
