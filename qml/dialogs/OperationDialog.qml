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
    property int previewTab: 0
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
            if (f.default !== undefined && f.default !== null) v[f.key] = (typeof f.default === "object") ? JSON.parse(JSON.stringify(f.default)) : f.default
            else if (f.kind === "column" && f.required) v[f.key] = guessColumn(f, cols)
            else if (f.kind === "columns" && f.required) v[f.key] = guessGroupColumn(f, cols)
            else if (f.kind === "select" && f.options.length) v[f.key] = f.options[0]
            else if (f.kind === "dataset" && backend.otherDatasetNames.length) v[f.key] = backend.otherDatasetNames[0]
            else if (f.kind === "conditions") v[f.key] = [{ column: backend.inspectColumn, operator: "==", value: "" }]
            else if (f.kind === "renames") v[f.key] = [{ old_name: backend.inspectColumn, new_name: "" }]
            else if (f.kind === "mapping") v[f.key] = [{ from: "", to: f.options && f.options.length ? f.options[0] : "" }]
            else if (f.kind === "conflicts") v[f.key] = [{ a: "", b: "", c: "", severity: "High" }]
        }
        // A saved IFRS mapping is {account: line item key}; the table edits rows.
        for (var j = 0; j < info.fields.length; j++) {
            var g = info.fields[j]
            if (g.kind === "ifrsmap" && v[g.key] && !Array.isArray(v[g.key])) {
                var m = v[g.key], ks = Object.keys(m)
                if (ks.length && typeof m[ks[0]] === "object")      // rows that arrived as an array-like object
                    v[g.key] = ks.map(function(i) { return m[i] })
                else
                    v[g.key] = ks.map(function(a) { return { account: a, name: "", line_item: (g.lineItems || {})[m[a]] || m[a],
                                                             confidence: "approved", note: "approved earlier" } })
            }
        }
        backend.clearOpPreview(); previewTab = 0
        values = v; rev++; aiPreviewed = false
        newName.text = ""
        open()
        previewTimer.restart()
    }
    function guessColumn(f, cols) {
        var want = /text|name|description|label|category|user|role|action|status/i.test(f.label) || info.category === "Text" || info.category === "AI" ? "text"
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
                                                mapping: cMapping, roles: cRoles, numbermap: cNumbers, conflicts: cConflicts, table: cTable, ifrsmap: cIfrsMap })[fieldBox.modelData.kind] || cText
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
                Segmented { visible: !!backend.opReport; model: ["Report", "Data"]; currentIndex: root.previewTab; onActivated: function(i) { root.previewTab = i } }
                Text { visible: !backend.opReport; text: "Live preview"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 15; font.weight: Font.DemiBold }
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
                visible: backend.opPreviewError === "" && (!root.aiOp || root.aiPreviewed) && (!backend.opReport || root.previewTab === 1)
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
            ReportView { Layout.fillWidth: true; Layout.fillHeight: true; report: backend.opReport
                         visible: backend.opPreviewError === "" && !!backend.opReport && root.previewTab === 0 }
            Item { Layout.fillHeight: true; visible: backend.opPreviewError !== "" || (root.aiOp && !root.aiPreviewed) }
        }
    }

    // ------------------------------------------------ field editors
    Component { id: cColumn
        SelectBox {
            readonly property string none: "(none)"
            model: { var c = parent.f.kind === "rightColumn" ? root.rightColumns() : backend.columnNames
                     return parent.f.required ? c : [none].concat(c) }
            Component.onCompleted: currentIndex = Math.max(0, model.indexOf(String(root.values[parent.f.key] || none)))
            onActivated: root.setValue(parent.f.key, currentText === none ? "" : currentText)
            Connections { target: root; function onRevChanged() {
                var want = String(root.values[parent.f.key] || (parent.f.required ? "" : none)); var i = find(want)
                if (parent.f.kind === "rightColumn" && i < 0 && count > 0) { root.setValue(parent.f.key, textAt(0)); return }
                if (i !== currentIndex) currentIndex = i } }
        } }
    Component { id: cSelect
        SelectBox {
            model: parent.f.kind === "dataset" ? backend.otherDatasetNames : parent.f.options
            // indexOf on the model, not find(): find() runs before the list is
            // populated and would show the first option, not the one chosen.
            readonly property string want: { root.rev; return String(root.values[parent.f.key] || "") }
            function sync() { var m = model || []; currentIndex = Math.max(0, m.indexOf ? m.indexOf(want) : find(want)) }
            onWantChanged: sync()
            Component.onCompleted: sync()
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
        ColumnLayout {
            property var f: parent.f
            spacing: 6
            RowsEditor { Layout.fillWidth: true; fieldKey: parent.f.key
                columns: parent.f.options && parent.f.options.length
                         ? [{ k: "from", kind: "text", w: 0.5, ph: "Category" }, { k: "to", kind: "select", w: 0.5, options: parent.f.options }]
                         : [{ k: "from", kind: "text", w: 0.5, ph: "When value is" }, { k: "to", kind: "text", w: 0.5, ph: "Replace with" }]
                blank: ({ from: "", to: parent.f.options && parent.f.options.length ? parent.f.options[0] : "" }); addLabel: "Add mapping" }
            Btn { visible: !!parent.f.fromValuesOf; kind: "soft"; compact: true; iconName: "refresh"; text: "Fill from " + (root.values[parent.f.fromValuesOf] || "column") + " values"
                  onClicked: { var src = root.values[parent.f.fromValuesOf]; var vals = backend.columnValues(src || "")
                               var opts = parent.f.options || [""]
                               root.setValue(parent.f.key, vals.slice(0, 40).map(function(x) { return { from: x, to: opts[0] } })) } }
        } }
    Component { id: cRoles
        Rectangle {
            property var f: parent.f
            implicitHeight: rolesCol.implicitHeight + 16; radius: theme.t.radiusMd; color: theme.t.surface2; border.color: theme.t.border
            Column {
                id: rolesCol; x: 10; y: 8; width: parent.width - 20; spacing: 6
                Repeater {
                    model: parent.parent.f.roles
                    RowLayout {
                        required property var modelData
                        width: rolesCol.width; spacing: 8
                        Column { Layout.preferredWidth: rolesCol.width * 0.46; spacing: 1
                            Text { width: parent.width; text: modelData.label + (modelData.required ? "" : "  ·  optional"); wrapMode: Text.Wrap
                                   color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: modelData.required ? Font.Medium : Font.Normal }
                            Text { visible: modelData.help !== ""; width: parent.width; text: modelData.help; wrapMode: Text.Wrap
                                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 10 } }
                        SelectBox {
                            Layout.fillWidth: true; implicitHeight: 30; font.pixelSize: 12
                            readonly property string fk: rolesCol.parent.f.key
                            model: ["(none)"].concat(backend.columnNames)
                            // indexOf on the model, not find(): find() runs before the list is
                            // populated and would show "(none)" for a mapped role.
                            readonly property string want: { root.rev; var m = root.values[fk] || {}; return m[modelData.key] || "(none)" }
                            function sync() { currentIndex = Math.max(0, model.indexOf(want)) }
                            onWantChanged: sync()
                            Component.onCompleted: sync()
                            onActivated: { var m = JSON.parse(JSON.stringify(root.values[fk] || {}))
                                           if (currentText === "(none)") delete m[modelData.key]; else m[modelData.key] = currentText
                                           root.setValue(fk, m) }
                        }
                    }
                }
            }
        } }
    Component { id: cNumbers
        GridLayout {
            property var f: parent.f
            columns: 2; rowSpacing: 6; columnSpacing: 8
            Repeater {
                model: parent.f.items.length * 2
                Loader {
                    required property int index
                    readonly property var item: parent.f.items[Math.floor(index / 2)]
                    Layout.fillWidth: index % 2 === 1
                    sourceComponent: index % 2 === 0 ? numLabel : numField
                }
            }
            Component { id: numLabel; Text { text: parent.item.label; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } }
            Component { id: numField
                Field { implicitHeight: 30; font.pixelSize: 12
                    readonly property string fk: parent.parent.f.key
                    text: { var m = root.values[fk] || {}; var v = m[parent.item.key]; return v === undefined || v === null ? "" : String(v) }
                    onTextEdited: { var m = JSON.parse(JSON.stringify(root.values[fk] || {})); m[parent.item.key] = text; root.setValue(fk, m) } } }
        } }
    Component { id: cConflicts
        ColumnLayout {
            property var f: parent.f
            spacing: 6
            Flow { spacing: 6; Layout.fillWidth: true
                Text { text: "Templates:"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12; height: 28; verticalAlignment: Text.AlignVCenter }
                Repeater {
                    model: Object.keys(parent.parent.f.templates || {})
                    Btn { required property string modelData; kind: "soft"; compact: true; text: modelData
                          onClicked: { var t = parent.parent.parent.f.templates[modelData]
                                       root.setValue(parent.parent.parent.f.key, t.map(function(p) { return { a: p[0], b: p[1], c: p[2] || "", severity: "High" } })) } }
                } }
            RowsEditor { Layout.fillWidth: true; fieldKey: parent.f.key
                columns: [{ k: "a", kind: "text", w: 0.3, ph: "Role A" }, { k: "b", kind: "text", w: 0.3, ph: "Role B" },
                          { k: "c", kind: "text", w: 0.18, ph: "Role C" }, { k: "severity", kind: "select", w: 0.22, options: ["Critical", "High", "Medium", "Low"] }]
                blank: ({ a: "", b: "", c: "", severity: "High" }); addLabel: "Add conflict" }
        } }

    // A table of rows whose columns come from the operation's spec
    // (provision-matrix buckets, mitigating controls, ...).
    Component { id: cTable
        RowsEditor { fieldKey: parent.f.key; columns: parent.f.columns || []
                     blank: parent.f.blank || ({}); addLabel: "Add row" } }

    // IFRS account mapping: Suggest fills the table from the account names
    // (fixed keyword rules), the auditor reviews each line, Apply approves.
    Component { id: cIfrsMap
        ColumnLayout {
            property var f: parent.f
            readonly property var rows: { root.rev; return root.values[f.key] || [] }
            spacing: 6
            RowLayout { Layout.fillWidth: true; spacing: 8
                Btn { kind: "soft"; compact: true; iconName: "refresh"; text: "Suggest from account names"
                      enabled: !!root.values.account_column
                      onClicked: root.setValue(parent.parent.f.key, backend.ifrsSuggest(root.values.account_column || "", root.values.name_column || "",
                                                                                     root.values.balance_column || "", parent.parent.rows)) }
                Text { Layout.fillWidth: true; elide: Text.ElideRight; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11
                       text: { var r = parent.parent.rows, n = 0, low = 0
                               for (var i = 0; i < r.length; i++) { if (r[i].line_item) n++; if (r[i].confidence === "low" || r[i].confidence === "none") low++ }
                               return r.length ? n + " of " + r.length + " mapped · " + low + " to look at" : "" } }
            }
            Repeater {
                id: mapRows
                model: parent.rows.length
                property var f: parent.f
                property var rows: parent.rows
                function update(i, k, val) { var a = JSON.parse(JSON.stringify(rows)); a[i][k] = val
                                             if (k === "line_item") { a[i].confidence = "kept"; a[i].note = val ? "kept · as chosen" : "" }
                                             root.setValue(f.key, a) }
                Rectangle {
                    id: mapRow
                    required property int index
                    readonly property var r: mapRows.rows[index] || ({})
                    Layout.fillWidth: true; implicitHeight: mr.implicitHeight + 16; radius: theme.t.radiusMd
                    color: theme.t.surface; border.color: /^(low|none)/.test(r.note || "") || !r.line_item ? theme.t.warning : theme.t.border
                    ColumnLayout { id: mr; x: 8; y: 8; width: parent.width - 16; spacing: 4
                        RowLayout { Layout.fillWidth: true; spacing: 6
                            Field { implicitHeight: 28; Layout.preferredWidth: 80; font.pixelSize: 12; placeholderText: "Account"; text: mapRow.r.account || ""
                                    onTextEdited: mapRows.update(mapRow.index, "account", text) }
                            Text { Layout.fillWidth: true; elide: Text.ElideRight; text: mapRow.r.name || ""; color: theme.t.text
                                   font.family: theme.t.fontUi; font.pixelSize: 12 }
                            Btn { kind: "ghost"; compact: true; iconName: "x"; implicitWidth: 26
                                  onClicked: { var a = mapRows.rows.slice(); a.splice(mapRow.index, 1); root.setValue(mapRows.f.key, a) } }
                        }
                        SelectBox { Layout.fillWidth: true; implicitHeight: 30; font.pixelSize: 12; model: mapRows.f.options
                                    readonly property string want: String(mapRow.r.line_item || "")
                                    function sync() { currentIndex = Math.max(0, (mapRows.f.options || []).indexOf(want)) }
                                    onWantChanged: sync()
                                    Component.onCompleted: sync()
                                    onActivated: mapRows.update(mapRow.index, "line_item", currentText) }
                        Text { Layout.fillWidth: true; visible: text !== ""; wrapMode: Text.Wrap; text: mapRow.r.note || (mapRow.r.line_item ? "" : "not mapped")
                               color: /^(low|none)/.test(mapRow.r.note || "") || !mapRow.r.line_item ? theme.t.warning : theme.t.text3
                               font.family: theme.t.fontUi; font.pixelSize: 11 }
                    }
                }
            }
            Btn { kind: "ghost"; compact: true; iconName: "plus"; text: "Add account"
                  onClicked: { var a = parent.rows.slice(); a.push({ account: "", name: "", line_item: "", confidence: "", note: "" }); root.setValue(parent.f.key, a) } }
        } }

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
                        sourceComponent: modelData.kind === "label" ? reLabel
                                       : (modelData.kind === "column" || modelData.kind === "select" || modelData.kind === "op") ? reSelect : reText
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
        IntValidator { id: intOnly }
        RegularExpressionValidator { id: numOnly; regularExpression: /^-?[0-9,]*[.]?[0-9]*$/ }
        Component { id: reText
            Field { implicitHeight: 32; font.pixelSize: 12; placeholderText: parent.spec.ph || ""
                    text: { var v = (re.rows[parent.rowIndex] || {})[parent.spec.k]; return v === undefined || v === null ? "" : String(v) }
                    validator: parent.spec.type === "int" ? intOnly : parent.spec.type === "number" ? numOnly : null
                    onTextEdited: re.update(parent.rowIndex, parent.spec.k, text)
                    Component.onCompleted: cursorPosition = 0 } }
        Component { id: reLabel
            Text { height: 32; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight; font.family: theme.t.fontUi; font.pixelSize: 11
                   readonly property string full: { var v = (re.rows[parent.rowIndex] || {})[parent.spec.k]; return v === undefined || v === null ? "" : String(v) }
                   text: full
                   color: /^(low|none)/.test(full) ? theme.t.warning : theme.t.text2
                   MouseArea { id: lma; anchors.fill: parent; hoverEnabled: true }
                   C.ToolTip.visible: lma.containsMouse && full !== "" && truncated; C.ToolTip.text: full; C.ToolTip.delay: 400 } }
        Component { id: reSelect
            SelectBox { implicitHeight: 32; font.pixelSize: 12
                model: parent.spec.kind === "column" ? backend.columnNames : parent.spec.options
                readonly property string want: String((re.rows[parent.rowIndex] || {})[parent.spec.k] || "")
                function sync() { var m = model || []; currentIndex = Math.max(0, m.indexOf ? m.indexOf(want) : find(want)) }
                onWantChanged: sync()
                Component.onCompleted: sync()
                onActivated: re.update(parent.rowIndex, parent.spec.k, currentText) } }
    }
}
