import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// Every component in one place, in the current theme.
C.ScrollView {
    id: root
    clip: true
    contentWidth: availableWidth

    component Section: ColumnLayout {
        property string title
        default property alias items: holder.data
        Layout.fillWidth: true; spacing: 12
        Text { text: parent ? title : ""; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 16; font.weight: Font.DemiBold }
        Flow { id: holder; Layout.fillWidth: true; spacing: 12 }
    }

    ColumnLayout {
        width: root.availableWidth - 64
        x: 32; y: 28
        spacing: 28
        ColumnLayout { spacing: 4
            Text { text: "CaatMaster components"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 26; font.weight: Font.DemiBold }
            Text { text: "Theme: " + theme.t.label + " · switch themes from the title bar; everything below re-renders live."
                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } }

        Section { title: "Buttons"
            Btn { text: "Run test"; kind: "primary"; iconName: "play" }
            Btn { text: "Apply"; kind: "primary"; iconName: "check" }
            Btn { text: "Refresh"; iconName: "refresh" }
            Btn { text: "Ask AI"; kind: "soft"; iconName: "sparkle" }
            Btn { text: "Undo"; kind: "ghost"; iconName: "undo" }
            Btn { text: "Delete dataset"; kind: "danger" }
            Btn { text: "Disabled"; enabled: false }
            Btn { text: "Columns"; kind: "ghost"; compact: true; iconName: "columns"; trailingIcon: "chevron-down" }
        }
        Section { title: "Inputs"
            Field { width: 260; placeholderText: "Search datasets"; leadingIcon: "search" }
            Field { width: 200; text: " – "; mono: true }
            SelectBox { width: 220; model: ["Amount", "Posted_By", "Approved_By"]; hint: "Decimal" }
            Segmented { model: ["First digit", "First two", "Last two"] }
            Item { width: 200; height: 34; CheckBox { anchors.verticalCenter: parent.verticalCenter; text: "Flag driving rows"; checked: true } }
            Item { width: 60; height: 34; Toggle { anchors.verticalCenter: parent.verticalCenter; checked: true } }
        }
        Section { title: "Chips and status"
            Chip { text: "2,000 rows"; tone: "outline" }
            Chip { text: "Accent"; tone: "accent" }
            Chip { text: "Acceptable"; tone: "success"; iconName: "check" }
            Chip { text: "Near limit"; tone: "warning"; iconName: "flag" }
            Chip { text: "SoD conflict"; tone: "danger" }
            Kbd { text: "Ctrl K" }
        }
        Section { title: "Cards"
            Card { width: 300; height: 150
                Column { spacing: 6
                    Text { text: "Open exceptions"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                    Text { text: "42"; color: theme.t.warningText; font.family: theme.t.fontUi; font.pixelSize: 30; font.weight: Font.DemiBold }
                    Rectangle { width: 268; height: 5; radius: 3; color: theme.t.hover; Rectangle { width: 170; height: 5; radius: 3; color: theme.t.warning } }
                    Text { text: "+5 since yesterday"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 } } }
            Card { width: 300; height: 150
                Column { spacing: 10; width: parent.width
                    Text { text: "Amount profile"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                    Histogram { width: parent.width; height: 80; values: backend.amountHistogram; highlightIndex: 15 } } }
            Card { width: 300; height: 150; elevation: 2
                Column { spacing: 8
                    Text { text: "Popover elevation"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                    Text { text: "Layered shadows render on the GPU and on\nvirtual desktops without one."; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } } }
        }
        Section { title: "Feedback"
            Item { width: 420; height: 46
                Toast { Component.onCompleted: show("Split Description into 2 columns · step 2", "success"); x: 0 } }
            ToolTipBubble { text: "AI assistant"; shown: true }
        }
    }
}
