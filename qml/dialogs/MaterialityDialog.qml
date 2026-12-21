import QtQuick
import QtQuick.Layouts
import "../components"

// ISA 320 materiality from a benchmark. Stores materiality,
// performance_materiality and clearly_trivial as project parameters, so
// tests can use {{performance_materiality}} as their threshold.
Modal {
    id: root
    width: 600; height: 610
    title: "Materiality"
    subtitle: "Overall, performance and clearly trivial, saved as project parameters"
    iconName: "hash"
    property var benchmarks: backend.materialityBenchmarks
    property var bm: benchmarks[bench.currentIndex] || ({})
    property var result: ({})
    property string error: ""
    function refresh() {
        result = backend.materialityPreview(bm.key || "", amount.text, pct.text, perf.text, trivial.text, rounding.text)
        error = result.error || ""
    }
    onOpened: {
        error = ""
        var m = backend.materialityInputs()
        if (m.benchmark) {
            for (var i = 0; i < benchmarks.length; i++) if (benchmarks[i].key === m.benchmark) bench.currentIndex = i
            amount.text = m.amount || ""; pct.text = m.pct || String(bm.default || ""); perf.text = m.perf_pct || "75"
            trivial.text = m.trivial_pct || "5"; rounding.text = m.rounding || ""
        }
        refresh()
    }
    footer: [
        Btn { text: "Cancel"; onClicked: root.close() },
        Btn { text: "Save to project"; kind: "primary"; iconName: "check"; enabled: amount.text.trim() !== "" && root.error === ""
              onClicked: { var e = backend.applyMateriality(root.bm.key, amount.text, pct.text, perf.text, trivial.text, rounding.text)
                           if (e === "") root.close(); else root.error = e } }
    ]
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24; spacing: 8
        Text { text: "Benchmark"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        SelectBox { id: bench; Layout.fillWidth: true; model: root.benchmarks.map(function(b) { return b.label })
                    onActivated: { pct.text = String(root.bm.default); root.refresh() } }
        Text { text: "Benchmark amount"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        RowLayout { Layout.fillWidth: true; spacing: 8
            Field { id: amount; Layout.fillWidth: true; placeholderText: "e.g. 2,400,000"; onTextChanged: root.refresh() }
            SelectBox { id: col; Layout.preferredWidth: 180; model: ["Total of column…"].concat(backend.columnNames)
                        onActivated: if (currentIndex > 0) { var v = backend.columnTotal(currentText)
                                                             if (v !== null && v !== undefined) amount.text = String(Math.round(v * 100) / 100) } }
        }
        GridLayout { Layout.fillWidth: true; columns: 4; columnSpacing: 10; rowSpacing: 4
            Text { text: "% of benchmark"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Text { text: "Performance % of overall"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Text { text: "Clearly trivial %"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Text { text: "Round down to"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Field { id: pct; Layout.fillWidth: true; text: String(root.bm.default || ""); onTextChanged: root.refresh() }
            Field { id: perf; Layout.fillWidth: true; text: "75"; onTextChanged: root.refresh() }
            Field { id: trivial; Layout.fillWidth: true; text: "5"; onTextChanged: root.refresh() }
            Field { id: rounding; Layout.fillWidth: true; placeholderText: "e.g. 1000"; onTextChanged: root.refresh() }
        }
        Text { text: "Usual range for " + (root.bm.label || "").toLowerCase() + ": " + (root.bm.range || ""); color: theme.t.text3
               font.family: theme.t.fontUi; font.pixelSize: 11 }
        Item { implicitHeight: 6 }
        Rectangle { Layout.fillWidth: true; implicitHeight: res.implicitHeight + 24; radius: theme.t.radiusMd
                    color: theme.t.surface; border.color: theme.t.border; visible: root.result.materiality !== undefined
            ColumnLayout { id: res; x: 12; y: 12; width: parent.width - 24; spacing: 6
                Repeater { model: [["Overall materiality", "materiality"], ["Performance materiality", "performance_materiality"],
                                   ["Clearly trivial", "clearly_trivial"]]
                    RowLayout { required property var modelData; Layout.fillWidth: true
                        Text { text: modelData[0]; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 }
                        Text { text: "{{" + modelData[1] + "}}"; color: theme.t.param; font.family: theme.t.fontMono; font.pixelSize: 11 }
                        Item { Layout.fillWidth: true }
                        Text { text: Number(root.result[modelData[1]] || 0).toLocaleString(Qt.locale("en_US"), "f", 2); color: theme.t.text
                               font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold; font.features: { "tnum": 1 } } } }
                Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: root.result.basis || ""; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                Repeater { model: root.result.notes || []
                    Text { required property string modelData; Layout.fillWidth: true; wrapMode: Text.Wrap; text: "⚠ " + modelData
                           color: theme.t.warning || theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } }
            } }
        Text { visible: root.error !== "" && amount.text.trim() !== ""; Layout.fillWidth: true; wrapMode: Text.Wrap; text: root.error
               color: theme.t.danger || "#c0392b"; font.family: theme.t.fontUi; font.pixelSize: 12 }
        Item { Layout.fillHeight: true }
    }
}
