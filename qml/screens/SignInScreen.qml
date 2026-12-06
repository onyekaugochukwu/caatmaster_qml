import QtQuick
import QtQuick.Layouts
import "../components"

// Shown at startup only when "Require sign-in" is on.
Rectangle {
    id: root
    color: theme.t.app
    MouseArea { anchors.fill: parent }
    Card {
        anchors.centerIn: parent; width: 400; height: 380; padding: 32; elevation: 3
        ColumnLayout {
            anchors.fill: parent; spacing: 10
            Rectangle { width: 40; height: 40; radius: 11; color: theme.t.accent
                Icon { anchors.centerIn: parent; name: "check"; size: 22; color: theme.t.onAccent; stroke: 3 } }
            Text { text: "Sign in to CaatMaster"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 20; font.weight: Font.DemiBold; Layout.topMargin: 6 }
            Text { text: "Work you save is attributed to this account."; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 }
            Item { implicitHeight: 6 }
            Field { id: user; Layout.fillWidth: true; placeholderText: "Username"; leadingIcon: "user"; Component.onCompleted: forceActiveFocus() }
            Field { id: pass; Layout.fillWidth: true; placeholderText: "Password"; echoMode: TextInput.Password; onAccepted: go.clicked() }
            Item { Layout.fillHeight: true }
            Btn { id: go; Layout.fillWidth: true; text: "Sign in"; kind: "primary"; enabled: user.text !== "" && pass.text !== ""
                  onClicked: backend.signIn(user.text, pass.text) }
        }
    }
}
