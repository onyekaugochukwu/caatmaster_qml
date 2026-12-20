import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// Test library: every audit, analytics and accounting-standard test, run
// on the active dataset; plus the tests already run in this project.
Item {
    id: root
    signal runTest(string op)
    signal openReport(string datasetId, int n)
    property string filter: ""
    readonly property var groups: [
        { title: "Rule libraries", icon: "flag", ops: ["rules_period_end_je_risk", "rules_sox_itgc_ap", "rules_coso_expense_travel"] },
        { title: "Fraud & anomaly", icon: "flag", ops: ["audit_benford_law", "audit_duplicate_detection", "audit_round_numbers", "audit_outlier_detection", "audit_gap_analysis", "audit_sequence_check", "ml_anomaly_iforest", "fuzzy_match_datasets"] },
        { title: "Controls", icon: "check", ops: ["sox_sod_analysis", "sox_access_review", "audit_flag_rows", "coso_risk_heatmap"] },
        { title: "Sampling & stratification", icon: "chart", ops: ["sampling", "sample_evaluation_mus", "sample_evaluation_attributes", "sample_evaluation_cvs", "stratification", "aging_analysis", "trend_analysis", "top_bottom", "cross_tabulation"] },
        { title: "Accounting standards", icon: "file", ops: ["ifrs9_staging", "ifrs9_provision_matrix", "ifrs9_scenario_ecl", "ifrs15_margin_cusum", "ifrs15_timing_gap", "ifrs16_lease_liability", "ias2_nrv_writedown", "ias12_dta_recoverability", "ias21_fx_rate_check", "ias36_implied_growth_rate", "ias37_provision_trend"] },
        { title: "Audit workflows (SOX, ISA)", icon: "check", ops: ["sox_control_evaluation", "isa505_confirmations", "isa550_related_parties", "isa560_subsequent_events", "isa600_group_scoping"] },
        { title: "Financial statements", icon: "file", ops: ["ifrs_consolidate", "ifrs_map_accounts", "ifrs_financial_statements", "ifrs_disclosure_agreement"] },
        { title: "Financial analysis", icon: "hash", ops: ["tb_integrity_check", "analytical_expectation", "financial_ratios", "altman_z_score", "vertical_analysis", "horizontal_analysis", "reshape_statement_to_concepts", "compare_datasets"] }
    ]
    function opInfo(id) { var ops = backend.operations; for (var i = 0; i < ops.length; i++) if (ops[i].id === id) return ops[i]; return null }

    // ------------------------------------------------------------ runs
    Rectangle {
        id: runs
        anchors.right: parent.right; width: 320; height: parent.height
        color: theme.t.chrome
        Rectangle { width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 16; spacing: 10
            Text { text: "Tests run in this project"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold }
            Text { visible: backend.testRuns.length === 0; Layout.fillWidth: true; wrapMode: Text.Wrap
                   text: "Run a test and its report appears here. Tests are saved as steps, so they re-run when the data is refreshed."
                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
            ListView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
                model: backend.testRuns
                delegate: Rectangle {
                    required property var modelData
                    width: ListView.view.width; height: 64; radius: theme.t.radiusMd
                    color: rma.containsMouse ? theme.t.hover : theme.t.surface; border.color: theme.t.border
                    Column { x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 3; width: parent.width - 24
                        Text { text: modelData.title; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold; width: parent.width; elide: Text.ElideRight }
                        Text { text: modelData.dataset + " · step " + modelData.n + (modelData.when ? " · " + modelData.when : ""); color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                        Text { text: modelData.detail; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11; width: parent.width; elide: Text.ElideRight } }
                    MouseArea { id: rma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: root.openReport(modelData.datasetId, modelData.n) }
                }
            }
        }
    }

    // ------------------------------------------------------------ library
    C.ScrollView {
        anchors.left: parent.left; anchors.right: runs.left; anchors.top: parent.top; anchors.bottom: parent.bottom
        contentWidth: availableWidth
        C.ScrollBar.vertical: ThinScrollBar {}
        ColumnLayout {
            width: parent.width - 48; x: 24; spacing: 18
            Item { implicitHeight: 4 }
            RowLayout { Layout.fillWidth: true
                ColumnLayout { spacing: 4
                    Text { text: "Tests"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 23; font.weight: Font.DemiBold }
                    Text { text: backend.hasDataset ? "Runs on " + backend.datasetName + " · " + backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows" : "Open a dataset to run tests"
                           color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } }
                Item { Layout.fillWidth: true }
                Field { Layout.preferredWidth: 260; leadingIcon: "search"; placeholderText: "Find a test"; onTextChanged: root.filter = text.toLowerCase() } }
            Repeater {
                model: root.groups
                ColumnLayout {
                    id: grp
                    required property var modelData
                    readonly property var items: modelData.ops.map(function(id) { return root.opInfo(id) }).filter(function(o) {
                        return o && (root.filter === "" || o.name.toLowerCase().indexOf(root.filter) >= 0 || o.description.toLowerCase().indexOf(root.filter) >= 0) })
                    visible: items.length > 0
                    Layout.fillWidth: true; spacing: 10
                    Row { spacing: 8
                        Icon { name: grp.modelData.icon; size: 15; color: theme.t.text2; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: grp.modelData.title; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold } }
                    GridLayout {
                        Layout.fillWidth: true; columns: Math.max(2, Math.floor(width / 250)); rowSpacing: 10; columnSpacing: 10
                        Repeater {
                            model: grp.items
                            Card {
                                id: tc
                                required property var modelData
                                Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.preferredHeight: 98; padding: 14
                                elevation: tma.containsMouse ? 2 : 1
                                border.color: tma.containsMouse ? theme.t.accent : theme.t.border
                                Column { width: parent.width; spacing: 6
                                    Text { text: tc.modelData.name; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold; width: parent.width; elide: Text.ElideRight }
                                    Text { text: tc.modelData.description; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; width: parent.width
                                           wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; lineHeight: 1.15 } }
                                Chip { visible: tc.modelData.kind === "dataset"; anchors.right: parent.right; anchors.bottom: parent.bottom; text: "new dataset"; tone: "outline" }
                                MouseArea { id: tma; anchors.fill: parent; anchors.margins: -14; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                            onClicked: root.runTest(tc.modelData.id) }
                            }
                        }
                    }
                }
            }
            Item { implicitHeight: 16 }
        }
    }
}
