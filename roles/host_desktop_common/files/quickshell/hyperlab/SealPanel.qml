// The panel under the Sfere seal (ADR 0069): the selected network on the
// left, its Machines on the right as the Machines view's cards, without
// their spheres. Every word is passed in by the view, which derives it from
// the sources; the panel draws and routes, nothing else. A card opens the
// existing Machine pane.
//
// Every line of the details can be read at any size: they scroll when they do
// not fit (wheel, drag, Page Up and Page Down through the view), and a thin
// line says so.

import QtQuick

Rectangle {
    id: panel

    required property var tokens
    required property var theme
    required property var icons
    // name, title, colour, subnet, summary, facts ([label, value]), rule,
    // empty words; null when no network can be shown.
    required property var detail
    // The same for every network: the widest decides the column, so that
    // selecting another one does not move the line beside it.
    required property var details
    required property var machines
    property string highlighted: ""
    // Each Machine's live words (state, load, GPU, focus), by name.
    property var notes: ({})
    // Shown instead of a network when the seal has none to show.
    property string absence: ""
    property bool offerCreate: false

    signal machineRequested(string identifier)
    signal createRequested()

    readonly property int inset: panel.tokens.spaceXl * 2
    readonly property int factGap: panel.tokens.spaceXl
    // The widest fact in each column of the grid, and the widest line above it.
    readonly property var widest: {
        const columns = [0, 0];
        let head = 0;

        for (const network of panel.details) {
            head = Math.max(head, subnetMetrics.advanceWidth(network.subnet),
                mark.width + panel.tokens.spaceSm + titleMetrics.advanceWidth(network.title));

            network.facts.forEach((fact, index) => {
                columns[index % 2] = Math.max(columns[index % 2],
                    labelMetrics.advanceWidth(fact[0]), valueMetrics.advanceWidth(fact[1]));
            });
        }

        return { "head": Math.ceil(head), "columns": columns.map(Math.ceil) };
    }
    readonly property int pairWidth: panel.widest.columns[0] + panel.factGap + panel.widest.columns[1]
    // The details' share of the panel, and the most they may take while a
    // card still fits beside them.
    readonly property real share: Math.min(420, panel.width * 0.32)
    readonly property real mostWidth: Math.max(panel.share,
        panel.width - panel.tokens.cardMinWidth - panel.inset)
    readonly property bool paired: panel.pairWidth + panel.inset <= panel.mostWidth
    // Never narrower than the widest row: an address is never broken.
    readonly property real factsWidth: Math.max(panel.share, panel.inset + Math.max(panel.widest.head,
        panel.paired ? panel.pairWidth : Math.max(...panel.widest.columns)))
    // The height the network's facts need, which the view gives the panel
    // when it has it.
    readonly property real neededHeight: facts.height + panel.tokens.spaceLg * 2
    // There is more of the details than the panel shows.
    readonly property bool scrolls: scroller.interactive

    // One page of the details up (-1) or down (1), with a line in common.
    function page(direction) {
        const step = Math.max(panel.tokens.spaceXl, scroller.height - panel.tokens.spaceSection);

        scroller.cancelFlick();
        scroller.contentY = Math.max(0, Math.min(scroller.contentHeight - scroller.height,
            scroller.contentY + direction * step));
    }

    // Another network starts from its top; the same one, read again by a
    // poll, stays where it is.
    readonly property string shownNetwork: panel.detail ? panel.detail.name : ""
    onShownNetworkChanged: {
        scroller.cancelFlick();
        scroller.contentY = 0;
    }

    objectName: "sfere-panel"
    color: panel.theme.recess
    border.width: panel.tokens.borderSize
    border.color: panel.theme.hairline
    radius: panel.tokens.radiusSurface
    clip: true

    // The network.
    Flickable {
        id: scroller

        objectName: "sfere-panel-details"
        width: panel.factsWidth
        height: panel.height
        visible: panel.detail !== null
        contentWidth: width
        // To the end of the last letters: neither the lines kept for a rule
        // nor the space under its last line is something to read.
        readonly property real written: facts.y + rule.y + rule.implicitHeight - rule.lineSpace
            + panel.tokens.borderSize
        contentHeight: written + (interactive ? panel.tokens.spaceMd : 0)
        interactive: written > height
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        Column {
            id: facts

            objectName: "sfere-panel-network"
            x: panel.tokens.spaceXl
            y: panel.tokens.spaceLg
            width: panel.factsWidth - panel.inset
            spacing: panel.tokens.spaceXs

            Row {
                spacing: panel.tokens.spaceSm

                Rectangle {
                    id: mark

                    anchors.verticalCenter: parent.verticalCenter
                    width: panel.tokens.markerSize
                    height: panel.tokens.spaceXl
                    radius: 2
                    color: panel.detail ? panel.detail.colour : panel.theme.textSecondary
                }

                ShellLabel {
                    id: title

                    objectName: "sfere-panel-title"
                    tokens: panel.tokens
                    role: "heading"
                    text: panel.detail ? panel.detail.title : ""
                    color: panel.theme.textPrimary
                }
            }

            ShellLabel {
                id: subnet

                objectName: "sfere-panel-subnet"
                tokens: panel.tokens
                role: "value"
                text: panel.detail ? panel.detail.subnet : ""
                color: panel.theme.textPrimary
            }

            ShellLabel {
                objectName: "sfere-panel-summary"
                width: parent.width
                tokens: panel.tokens
                role: "body"
                wrapMode: Text.Wrap
                text: panel.detail ? panel.detail.summary : ""
                color: panel.theme.textSecondary
            }

            Grid {
                columns: panel.paired ? 2 : 1
                columnSpacing: panel.factGap
                rowSpacing: panel.tokens.spaceSm
                topPadding: panel.tokens.spaceSm

                Repeater {
                    model: panel.detail ? panel.detail.facts : []

                    Column {
                        required property var modelData

                        spacing: 2

                        ShellLabel {
                            tokens: panel.tokens
                            role: "meta"
                            text: modelData[0]
                            color: panel.theme.textQuiet
                        }

                        ShellLabel {
                            objectName: "sfere-fact-" + modelData[0]
                            tokens: panel.tokens
                            role: "mono"
                            text: modelData[1]
                            color: panel.theme.textPrimary
                        }
                    }
                }
            }

            ShellDivider {
                width: parent.width
                vertical: false
                tokens: panel.tokens
                theme: panel.theme
            }

            // Three lines are kept for every rule, so selecting another network
            // does not resize the panel and the seal above it. On a narrow page a
            // rule may need a fourth line, and gets it.
            ShellLabel {
                id: rule

                objectName: "sfere-panel-rule"
                width: parent.width
                height: Math.max(implicitHeight, spacedLine * 3)
                tokens: panel.tokens
                role: "meta"
                wrapMode: Text.Wrap
                text: panel.detail ? panel.detail.rule : ""
                color: panel.theme.textSecondary
            }
        }
    }

    // The details say that there is more of them, as the pages do
    // (WorkspaceFrame): a thin neutral line, only while there is.
    Rectangle {
        objectName: "sfere-panel-more"
        x: panel.factsWidth - width - 2
        y: scroller.contentY / Math.max(1, scroller.contentHeight) * scroller.height
        visible: scroller.visible && scroller.interactive
        width: 2
        height: scroller.height * (scroller.height / Math.max(1, scroller.contentHeight))
        radius: 1
        color: panel.theme.boundaryStrong
        opacity: 0.8
    }

    ShellLabel {
        objectName: "sfere-panel-absence"
        x: panel.tokens.spaceXl
        y: panel.tokens.spaceLg
        width: panel.factsWidth - panel.inset
        visible: panel.detail === null
        tokens: panel.tokens
        role: "body"
        wrapMode: Text.Wrap
        text: panel.absence
        color: panel.theme.textSecondary
    }

    Rectangle {
        x: panel.factsWidth
        y: 0
        width: panel.tokens.borderSize
        height: panel.height
        color: panel.theme.hairline
    }

    // Its Machines.
    Flickable {
        id: cards

        objectName: "sfere-panel-cards"
        x: panel.factsWidth + panel.tokens.spaceXl
        y: panel.tokens.spaceLg
        width: panel.width - x - panel.tokens.spaceXl
        height: panel.height - panel.tokens.spaceLg * 2
        // A page too narrow for the details and a card moves sideways too.
        contentWidth: Math.max(width, panel.machines.length > 0 ? panel.tokens.cardMinWidth : 0)
        contentHeight: flow.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Flow {
            id: flow

            width: cards.width
            spacing: panel.tokens.cardGap

            Repeater {
                model: panel.machines

                Column {
                    id: card

                    required property var modelData

                    readonly property string name: String(card.modelData.name)

                    spacing: 2

                    MachineTile {
                        width: Math.max(panel.tokens.cardMinWidth,
                            Math.min(panel.tokens.cardMaxWidth,
                                (cards.width - panel.tokens.cardGap * 2) / 3))
                        tokens: panel.tokens
                        theme: panel.theme
                        icons: panel.icons
                        machine: card.modelData
                        selected: card.name === panel.highlighted
                        onActivated: panel.machineRequested(card.name)
                    }

                    ShellLabel {
                        objectName: "sfere-card-live-" + card.name
                        tokens: panel.tokens
                        role: "meta"
                        text: Object.prototype.hasOwnProperty.call(panel.notes, card.name)
                            ? panel.notes[card.name] : ""
                        color: panel.theme.textSecondary
                    }
                }
            }
        }

        // An empty network says so, in the network's own terms.
        ShellLabel {
            objectName: "sfere-panel-empty"
            width: cards.width
            visible: panel.detail !== null && panel.machines.length === 0
            tokens: panel.tokens
            role: "body"
            wrapMode: Text.Wrap
            text: panel.detail ? panel.detail.empty : ""
            color: panel.theme.textSecondary
        }
    }

    // Never shown: the fonts of the facts, for their widths.
    ShellLabel {
        id: labelProbe

        visible: false
        tokens: panel.tokens
        role: "meta"
    }

    ShellLabel {
        id: valueProbe

        visible: false
        tokens: panel.tokens
        role: "mono"
    }

    FontMetrics {
        id: titleMetrics

        font: title.font
    }

    FontMetrics {
        id: subnetMetrics

        font: subnet.font
    }

    FontMetrics {
        id: labelMetrics

        font: labelProbe.font
    }

    FontMetrics {
        id: valueMetrics

        font: valueProbe.font
    }

    // No Machines at all: the one thing to do next.
    ShellControl {
        objectName: "sfere-create"
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: panel.tokens.spaceLg
        visible: panel.offerCreate
        tokens: panel.tokens
        theme: panel.theme
        accessibleName: "Create a Machine"

        content: [
            ShellLabel {
                anchors.verticalCenter: parent.verticalCenter
                tokens: panel.tokens
                role: "label"
                text: "Create a Machine"
                color: panel.theme.textPrimary
            }
        ]

        onActivated: panel.createRequested()
    }
}
