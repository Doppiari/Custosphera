// HyperLab typography primitive (V447-C9.3).
//
// Every string in the shell is rendered through one component so the product
// has a single reading hierarchy. The role decides family, size, line
// height, weight and tracking; a caller names the job of the text and picks
// an explicit tone.
//
//   display  sans 24/39 600   workspace title
//   title    sans 20/33 600   machine name
//   heading  sans 18/29 600   page heading
//   section  sans 16/26 600   section heading
//   body     sans 14/22 400   main interface text
//   meta     sans 13/21 400   metadata
//   label    sans 12/20 500   short provenance / section labels (caps)
//   bar      sans 13/21 500   rail text
//   value    mono 16/29 500   technical values (tabular)
//   mono     mono 13/23 400   identifiers, shortcuts
//
// Nothing essential renders below 13px. Presentation only.

import QtQuick

Text {
    id: label

    required property var tokens

    property string role: "body"
    property bool caps: false

    readonly property bool monoRole:
        label.role === "value" || label.role === "mono"

    font.family:
        label.monoRole
        ? label.tokens.fontMono
        : label.tokens.fontSans

    font.pixelSize: {
        switch (label.role) {
        case "display":
            return label.tokens.fontDisplay;
        case "title":
            return label.tokens.fontTitle;
        case "heading":
            return label.tokens.fontHeading;
        case "section":
            return label.tokens.fontValue;
        case "label":
            return label.tokens.fontLabel;
        case "meta":
        case "bar":
        case "mono":
            return label.tokens.fontMeta;
        case "value":
            return label.tokens.fontValue;
        default:
            return label.tokens.fontBody;
        }
    }

    // Qt puts the space of a line height only below the line, so a word in a
    // control would stand too high. A text that can only be one line gets no
    // line height: the same space goes above and below it instead. A text that
    // may wrap, or carries its own line breaks, keeps the space between its
    // lines. Both take whole pixels, so whatever stands under a label starts
    // on a whole pixel too. Nothing here reads the label's own size: that
    // would lay the text out again from inside its own layout.
    readonly property bool singleLine:
        label.maximumLineCount === 1
        || (
            label.wrapMode === Text.NoWrap
            && !/[\n\u2028\u2029]/.test(label.text)
        )
    // Qt rounds the height of a line up to a whole pixel.
    readonly property int fontLine: Math.ceil(lineMetrics.height)
    readonly property int spacedLine: Math.round(label.fontLine * 1.3)
    readonly property int lineSpace: label.spacedLine - label.fontLine
    // An odd space cannot be halved: its last pixel goes on the side that
    // brings the capitals nearer the middle, with the baseline on the whole
    // pixel where it is drawn. When both are as near it goes below, so every
    // role leans the way the icons beside it do.
    readonly property int spaceAbove: {
        const capitals =
            (label.spacedLine + lineMetrics.tightBoundingRect("H").height) / 2;

        return Math.max(
            Math.floor(label.lineSpace / 2),
            Math.min(
                Math.ceil(label.lineSpace / 2),
                Math.ceil(capitals - Math.round(lineMetrics.ascent) - 0.5)
            )
        );
    }

    lineHeight:
        label.singleLine ? 1 : label.spacedLine / Math.max(1, label.fontLine)
    topPadding: label.singleLine ? label.spaceAbove : 0
    bottomPadding: label.singleLine ? label.lineSpace - label.spaceAbove : 0

    FontMetrics {
        id: lineMetrics

        font: label.font
    }

    font.weight: {
        switch (label.role) {
        case "display":
        case "title":
        case "heading":
        case "section":
            return Font.DemiBold;
        case "label":
        case "bar":
        case "value":
            return Font.Medium;
        default:
            return Font.Normal;
        }
    }

    font.letterSpacing:
        label.role === "label" || label.caps
        ? label.tokens.trackingLabel
        : 0

    font.capitalization:
        label.role === "label" || label.caps
        ? Font.AllUppercase
        : Font.MixedCase

    font.features: label.monoRole ? ({ "tnum": 1 }) : ({})

    textFormat: Text.PlainText
    renderType: Text.NativeRendering
    elide: Text.ElideRight

    // An elided string still has to be reachable, so the full text is always
    // the accessible name even when the visible run is cut.
    Accessible.role: Accessible.StaticText
    Accessible.name: label.text
}
