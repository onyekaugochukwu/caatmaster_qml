import QtQuick

// Soft elevation built from translucent layers, so it renders on GPU and on
// the software renderer (virtual desktops) alike. Place it behind a card,
// filling the card's bounds.
Item {
    id: root
    property real radius: theme.t.radiusLg
    property int level: 1          // 1 = card, 2 = popover, 3 = dialog
    readonly property real k: theme.t.shadowStrength
    Repeater {
        model: root.level === 3 ? 6 : root.level === 2 ? 4 : 3
        Rectangle {
            required property int index
            readonly property int spread: (index + 1) * (root.level === 3 ? 3 : 2)
            x: -spread / 2; y: spread / 2 + (root.level === 3 ? 4 : 1)
            width: root.width + spread; height: root.height + spread / 2
            radius: root.radius + spread / 2
            color: theme.t.shadow
            opacity: Math.min(0.5, (root.level === 3 ? 0.035 : 0.022) * root.k)
        }
    }
}
