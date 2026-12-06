import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// One dialog for every engine operation: the form is built from the
// operation registry's parameter schema, the preview re-runs the real
// operation as you type, and Apply records it as a step (or a new dataset).
Modal {
    id: root
    width: Math.min(1120, parent ? parent.width - 80 : 1120); height: Math.min(720, parent ? parent.height - 60 : 720)
    property string opId: ""
    property var info: ({})
    property var values: ({})
    property int rev: 0               // bumps when values change, for bindings
    property bool asNewDataset: false
    property string aiMessageId: ""
    onClosed: aiMessageId = ""
    title: info.name || ""
    subtitle: (info.category || "") + "  ·  " + backend.datasetName + "  ·  " + backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows"
    iconName: info.icon || "sliders"
    footerNote: info.kind === "dataset" ? "Creates a new dataset · the source stays unchanged"
              : asNewDataset ? "Creates a new dataset from " + backend.datasetName
              : "Recorded as step " + (backend.stepCount + 1) + " · Ctrl Z to undo"

    function openFor(op, preset) {
        opId = op
        info = backend.operationInfo(op)
        asNewDataset = !!info.defaultNewDataset
        var v = {}
        var cols = backend.columnTypes
        for (var i = 0; i < info.fields.length; i++) {
            var f = info.fields[i]
            if (preset && preset[f.key] !== undefined) { v[f.key] = preset[f.key]; continue }
            if (f.default !== undefined && f.default !== null) v[f.key] = f.default
            else if (f.kind === "column" && f.required) v[f.key] = guessColumn(f, cols)
            else if (f.kind === "columns" && f.required) v[f.key] = guessGroupColumn(f, cols)
            else if (f.kind === "select" && f.options.length) v[f.key] = f.options[0]
            else if (f.kind === "dataset" && backend.otherDatasetNames.length) v[f.key] = backend.otherDatasetNames[0]
            else if (f.kind === "conditions") v[f.key] = [{ column: backend.inspectColumn, operator: "==", value: "" }]
            else if (f.kind === "renames") v[f.key] = [{ old_name: backend.inspectColumn, new_name: "" }]
            else if (f.kind === "mapping") v[f.key] = [{ from: "", to: "" }]
        }
        backend.clearOpPreview()
        values = v; rev++; aiPreviewed = false
        newName.text = ""
        open()
        previewTimer.restart()
    }
    function guessColumn(f, cols) {
        var want = /text|name|description|label|category/i.test(f.label) || info.category === "Text" || info.category === "AI" ? "text"
                 : /date|time|period/i.test(f.key + f.label) || info.category === "Date & time" ? "date"
                 : /amount|value|number|numeric|target|score|debit|credit|revenue|cost/i.test(f.key + f.label) || /Number|Statistics|Machine/.test(info.category) ? "num" : ""
        var insp = backend.inspectColumn
        for (var i = 0; i < cols.length; i++) if (cols[i].name === insp && (want === "" || cols[i].kind === want)) return insp
        if (want !== "") for (var j = 0; j < cols.length; j++) if (cols[j].kind === want) return cols[j].name
        return insp || (cols.length ? cols[0].name : "")
    }
    function guessGroupColumn(f, cols) {
        // grouping/keys → a text column that repeats; other column lists → the inspected column
        var prof = backend.columnProfiles
        if (/group|key|id_vars|columns_to_check|^columns$/i.test(f.key)) {
            for (var i = 0; i < prof.length; i++)
                if (prof[i].kind === "text" && prof[i].note !== "all unique") return [prof[i].name]
        }
        return backend.inspectColumn ? [backend.inspectColumn] : []
    }
    function setValue(k, v) { var o = values; o[k] = v; values = o; rev++; previewTimer.restart() }
    function rightColumns() { rev; return values.right_dataset ? backend.datasetColumns(values.right_dataset) : [] }

    property bool aiOp: info.kind === "ai"
    property bool aiPreviewed: false
    Timer { id: previewTimer; interval: 260
            onTriggered: if (root.opId && !root.aiOp) backend.previewOperation(root.opId, root.values) }
    function runAiPreview() { aiPreviewed = true; backend.previewOperation(root.opId, root.values) }

    footer: [
        Segmented { visible: root.info.kind !== "dataset"; model: ["Add as step", "New dataset"]; currentIndex: root.asNewDataset ? 1 : 0
                    onActivated: function(i) { root.asNewDataset = i === 1 } },
        Field { id: newName; visible: root.asNewDataset || root.info.kind === "dataset"; width: 200; implicitHeight: 34
                placeholderText: "New dataset name" },
        Btn { text: "Cancel"; onClicked: root.close() },
        Btn { text: root.asNewDataset || root.info.kind === "dataset" ? "Create dataset" : "Apply"; kind: "primary"; iconName: "check"
              enabled: root.aiOp ? (backend.aiConfigured && root.aiPreviewed && backend.opPreviewError === "") : backend.opPreviewError === ""
              onClicked: if (backend.applyOperation(root.opId, root.values, root.asNewDataset, newName.text)) {
                  if (root.aiMessageId !== "") backend.markAiProposal(root.aiMessageId, true)
                  root.close() } }
    ]

    RowLayout {
        anchors.fill: parent; spacing: 0
        // ------------------------------------------------ form
        C.ScrollView {
            Layout.preferredWidth: 380; Layout.fillHeight: true
            contentWidth: availableWidth; clip: true
            C.ScrollBar.vertical: ThinScrollBar {}
            ColumnLayout {
                width: 380 - 40; x: 20; spacing: 16
                Item { implicitHeight: 4 }
                Text { Layout.fillWidth: true; text: root.info.description || ""; wrapMode: Text.Wrap; color: theme.t.text2
                       font.family: theme.t.fontUi; font.pixelSize: 12; lineHeight: 1.25; visible: text !== "" }
                Text { visible: !!root.info.fields && root.info.fields.length === 0; text: "This operation has no settings."
                       color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
                Repeater {
                    model: root.info.fields || []
                    ColumnLayout {
                        id: fieldBox
                        required property var modelData
                        Layout.fillWidth: true; spacing: 6
                        RowLayout { Layout.fillWidth: true; visible: fieldBox.modelData.kind !== "bool"
                            Text { text: fieldBox.modelData.label; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                            Text { visible: !fieldBox.modelData.required; text: "optional"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                            Item { Layout.fillWidth: true } }
                        Loader {
                            Layout.fillWidth: true
                            property var f: fieldBox.modelData
                            sourceComponent: ({ column: cColumn, rightColumn: cColumn, dataset: cSelect, select: cSelect, columns: cMulti,
                                                datasets: cMulti, multiselect: cMulti, bool: cBool, int: cNumber, float: cNumber,
                                                longtext: cLong, json: cLong, conditions: cConditions, renames: cRenames,
                                                mapping: cMapping })[fieldBox.modelData.kind] || cText
                        }
                        Text { visible: fieldBox.modelData.help !== ""; Layout.fillWidth: true; wrapMode: Text.Wrap; text: fieldBox.modelData.help
                               color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                    }
                }
                Item { implicitHeight: 12 }
            }
        }
        Rectangle { Layout.preferredWidth: 1; Layout.fillHeight: true; color: theme.t.border }
        // ------------------------------------------------ preview
        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 20; spacing: 12
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text { text: "Live preview"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 15; font.weight: Font.DemiBold }
                Text { text: root.aiOp ? "first " + (backend.opPreviewInfo.sampleRows || 10) + " rows · each row is one AI call"
                           : backend.opPreviewInfo.sampled ? "first 20,000 rows" : "whole dataset"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Btn { visible: root.aiOp; text: root.aiPreviewed ? "Preview again" : "Preview on 10 rows"; compact: true; kind: "soft"; iconName: "sparkle"
                      enabled: backend.aiConfigured; onClicked: root.runAiPreview() }
                Item { Layout.fillWidth: true }
                Chip { visible: backend.opPreviewError === "" && backend.opPreviewInfo.rowsAfter !== undefined
                       tone: backend.opPreviewInfo.rowsAfter === backend.opPreviewInfo.rowsBefore ? "outline" : "accent"
                       text: (backend.opPreviewInfo.rowsBefore || 0).toLocaleString(Qt.locale("en_US"), "f", 0) + " → "
                             + (backend.opPreviewInfo.rowsAfter || 0).toLocaleString(Qt.locale("en_US"), "f", 0) + " rows" }
                Chip { visible: (backend.opPreviewInfo.newColumns || []).length > 0; tone: "success"; iconName: "plus"
                       text: (backend.opPreviewInfo.newColumns || []).length + " new column" + ((backend.opPreviewInfo.newColumns || []).length === 1 ? "" : "s") }
                Chip { visible: (backend.opPreviewInfo.removedColumns || []).length > 0 && backend.opPreviewInfo.rowsAfter === backend.opPreviewInfo.rowsBefore; tone: "warning"
                       text: (backend.opPreviewInfo.removedColumns || []).length + " removed" }
                Chip { visible: (backend.opPreviewInfo.datasets || 0) > 0; tone: "accent"; iconName: "table"
                       text: backend.opPreviewInfo.datasets + " datasets" }
                Text { visible: backend.opPreviewInfo.ms !== undefined; text: (backend.opPreviewInfo.ms || 0) + " ms"; color: theme.t.text3
                       font.family: theme.t.fontUi; font.pixelSize: 11 }
            }
            Rectangle {
                visible: backend.opPreviewError !== "" && (!root.aiOp || root.aiPreviewed)
                Layout.fillWidth: true; implicitHeight: et.implicitHeight + 22; radius: theme.t.radiusMd
                color: theme.t.dangerSoft
                Icon { x: 12; y: 12; name: "alert"; size: 15; color: theme.t.dangerText }
                Text { id: et; x: 36; y: 11; width: parent.width - 48; wrapMode: Text.Wrap; text: backend.opPreviewError
                       color: theme.t.dangerText; font.family: theme.t.fontUi; font.pixelSize: 12; maximumLineCount: 5; elide: Text.ElideRight }
            }
            Text { visible: root.aiOp && !root.aiPreviewed; Layout.fillWidth: true; wrapMode: Text.Wrap
                   text: backend.aiConfigured ? "AI operations call your AI provider once per row, so the preview only runs when you ask for it."
                                              : "Connect an AI provider (Assistant → settings) to run AI operations."
                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 }
            DataGrid {
                id: pgrid
                Layout.fillWidth: true; Layout.fillHeight: true
                visible: backend.opPreviewError === "" && (!root.aiOp || root.aiPreviewed)
                model: opPreviewModel
                profiles: backend.opPreviewColumnProfiles
                Connections { target: backend; function onOpPreviewChanged() {
                    var n = backend.opPreviewInfo.newColumns || []
                    if (n.length) revealT.restart() } }
                Timer { id: revealT; interval: 60; onTriggered: {
                    var names = backend.opPreviewColumnProfiles.map(function(p){ return p.name })
                    var n = backend.opPreviewInfo.newColumns || []
                    var i = names.indexOf(n[n.length - 1]); if (i >= 0) pgrid.revealColumn(i) } }
            }
            Item { Layout.fillHeight: true; visible: backend.opPreviewError !== "" || (root.aiOp && !root.aiPreviewed) }
        }
    }

    // ------------------------------------------------ field editors
    Component { id: cColumn
        SelectBox {
            readonly property string none: "(none)"
            model: { var c = parent.f.kind === "rightColumn" ? root.rightColumns() : backend.columnNames
                     return parent.f.required ? c : [none].concat(c) }
            Component.onCompleted: currentIndex = Math.max(0, find(String(root.values[parent.f.key] || none)))
            onActivated: root.setValue(parent.f.key, currentText === none ? "" : currentText)
            Connections { target: root; function onRevChanged() {
                var want = String(root.values[parent.f.key] || (parent.f.required ? "" : none)); var i = find(want)
                if (parent.f.kind === "rightColumn" && i < 0 && count > 0) { root.setValue(parent.f.key, textAt(0)); return }
                if (i !== currentIndex) currentIndex = i } }
        } }
    Component { id: cSelect
        SelectBox {
            model: parent.f.kind === "dataset" ? backend.otherDatasetNames : parent.f.options
            Component.onCompleted: currentIndex = Math.max(0, find(String(root.values[parent.f.key] || "")))
            onActivated: root.setValue(parent.f.key, currentText)
        } }
    Component { id: cMulti
        MultiSelect {
            options: parent.f.kind === "datasets" ? backend.otherDatasetNames : parent.f.kind === "multiselect" ? parent.f.options : backend.columnNames
            value: { var x = root.values[parent.f.key]; return x && typeof x !== "string" && x.length !== undefined ? Array.prototype.slice.call(x) : [] }
            placeholder: parent.f.kind === "datasets" ? "Choose datasets" : parent.f.kind === "multiselect" ? "Choose" : "Choose columns"
            onEdited: root.setValue(parent.f.key, value)
        } }
    Component { id: cBool
        Toggle { text: parent.f.label; checked: !!root.values[parent.f.key]; onToggled: root.setValue(parent.f.key, checked) } }
    Component { id: cNumber
        Field { text: root.values[parent.f.key] !== undefined && root.values[parent.f.key] !== null ? String(root.values[parent.f.key]) : ""
                placeholderText: parent.f.placeholder || (parent.f.kind === "int" ? "Whole number" : "Number")
                validator: parent.f.kind === "int" ? intV : null
                onTextEdited: root.setValue(parent.f.key, text)
                IntValidator { id: intV } } }
    Component { id: cText
        Field { text: root.values[parent.f.key] !== undefined && root.values[parent.f.key] !== null ? String(root.values[parent.f.key]) : ""
                placeholderText: parent.f.placeholder || (parent.f.kind === "tags" ? "Values, separated by commas" : parent.f.kind === "numbers" ? "e.g. 0, 100, 1000" : "")
                onTextEdited: root.setValue(parent.f.key, text) } }
    Component { id: cLong
        Rectangle {
            implicitHeight: 110; radius: theme.t.radiusMd; color: theme.t.surface
            border.color: ta.activeFocus ? theme.t.accent : theme.t.borderStrong
            C.ScrollView { anchors.fill: parent; anchors.margins: 1
                C.TextArea { id: ta; wrapMode: TextEdit.Wrap; color: theme.t.text; font.family: theme.t.fontMono; font.pixelSize: 12
                    placeholderText: parent.parent.parent.f.placeholder || (parent.parent.parent.f.kind === "json" ? "JSON, e.g. {\"key\": \"value\"}" : "")
                    placeholderTextColor: theme.t.text3; background: null; selectByMouse: true
                    text: { var v = root.values[parent.parent.parent.f.key]; return v === undefined || v === null ? "" : (typeof v === "string" ? v : JSON.stringify(v)) }
                    onTextChanged: if (activeFocus) root.setValue(parent.parent.parent.f.key, text) } }
        } }
    Component { id: cConditions
        RowsEditor { fieldKey: parent.f.key; columns: [{ k: "column", kind: "column", w: 0.38 }, { k: "operator", kind: "op", w: 0.27, options: parent.f.options },
                                                    { k: "value", kind: "text", w: 0.35, ph: "Value" }]
                     blank: ({ column: backend.inspectColumn, operator: "==", value: "" }); addLabel: "Add condition" } }
    Component { id: cRenames
        RowsEditor { fieldKey: parent.f.key; columns: [{ k: "old_name", kind: "column", w: 0.5 }, { k: "new_name", kind: "text", w: 0.5, ph: "New name" }]
                     blank: ({ old_name: "", new_name: "" }); addLabel: "Add rename" } }
    Component { id: cMapping
        RowsEditor { fieldKey: parent.f.key; columns: [{ k: "from", kind: "text", w: 0.5, ph: "When value is" }, { k: "to", kind: "text", w: 0.5, ph: "Replace with" }]
                     blank: ({ from: "", to: "" }); addLabel: "Add mapping" } }

    component RowsEditor: ColumnLayout {
        id: re
        property string fieldKey
        property var columns: []
        property var blank: ({})
        property string addLabel: "Add"
        readonly property var rows: { root.rev; return root.values[fieldKey] || [] }
        spacing: 6
        function update(i, k, v) { var a = JSON.parse(JSON.stringify(re.rows)); a[i][k] = v; root.setValue(re.fieldKey, a) }
        Repeater {
            model: re.rows.length
            RowLayout {
                id: rowItem
                required property int index
                Layout.fillWidth: true; spacing: 6
                Repeater {
                    model: re.columns
                    Loader {
                        required property var modelData
                        Layout.fillWidth: true; Layout.preferredWidth: modelData.w * 100; Layout.minimumWidth: 40
                        sourceComponent: modelData.kind === "text" ? reText : reSelect
                        property var spec: modelData
                        property int rowIndex: rowItem.index
                    }
                }
                Btn { kind: "ghost"; compact: true; iconName: "x"; implicitWidth: 28
                      onClicked: { var a = re.rows.slice(); a.splice(rowItem.index, 1); root.setValue(re.fieldKey, a) } }
            }
        }
        Btn { kind: "ghost"; compact: true; iconName: "plus"; text: re.addLabel
              onClicked: { var a = re.rows.slice(); a.push(JSON.parse(JSON.stringify(re.blank))); root.setValue(re.fieldKey, a) } }
        Component { id: reText
            Field { implicitHeight: 32; font.pixelSize: 12; placeholderText: parent.spec.ph || ""
                    text: (re.rows[parent.rowIndex] || {})[parent.spec.k] || ""
                    onTextEdited: re.update(parent.rowIndex, parent.spec.k, text) } }
        Component { id: reSelect
            SelectBox { implicitHeight: 32; font.pixelSize: 12
                model: parent.spec.kind === "column" ? backend.columnNames : parent.spec.options
                Component.onCompleted: currentIndex = Math.max(0, find(String((re.rows[parent.rowIndex] || {})[parent.spec.k] || "")))
                onActivated: re.update(parent.rowIndex, parent.spec.k, currentText) } }
    }
}
