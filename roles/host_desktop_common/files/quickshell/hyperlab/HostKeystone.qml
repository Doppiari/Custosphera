// The host at the centre of the Sfere seal (ADR 0056, ADR 0069).
//
// The containment ring and the core keep geometry B's named proportions,
// read from IsolationGlyph, which draws the ring; its blades are left out
// (operator, 2026-11-30: no arcs around the host). A glass NetworkSphere of
// character 0 sits at the core's radius, lit in a luminous grey derived from
// the host's provenance grey, over a soft glow of the same grey. The ring
// carries one port per network the caller passes, at the angle of that
// network's spoke: an open port, or a sealed one (a circle with a slash) for
// an isolated network.
//
// `beat` is the core's light, 0..1, which the caller derives from the
// freshness of its sources; the core itself never moves on its own, and the
// glow follows the same light, so stale data still reads as a dim host.

import QtQuick
import QtQuick.Shapes

Item {
    id: keystone

    required property var tokens
    required property var theme
    // R, the outer radius of the blades.
    required property real radius
    // name, angle (radians, screen coordinates), sealed, colour, lit
    required property var ports
    required property real beat
    property real textureScale: 1

    readonly property color metal: keystone.theme.provenanceColor("host")
    // The host's grey lifted toward the primary text tone: still grey, never
    // a new hue, and bright enough to read as lit against the floor.
    readonly property color luminous: keystone.theme.mix(keystone.metal, keystone.theme.textPrimary, 0.45)
    readonly property color clear: keystone.theme.alpha(keystone.theme.textPrimary, 0)

    // The glyph's own measures, for the ports, the core and the contract.
    readonly property real outerRadius: glyph.outerRadius
    readonly property real innerRadius: glyph.innerRadius
    readonly property real cutOffset: glyph.cutOffset
    readonly property real ringRadius: glyph.outerRadius * glyph.ringRadiusRatio
    readonly property real ringStroke: glyph.strokeWidth
    readonly property real coreRadius: glyph.coreRadius
    readonly property real portSize: Math.max(keystone.tokens.markerSize + 3, keystone.radius * 0.1)

    width: keystone.radius * 2
    height: keystone.radius * 2
    Accessible.ignored: true

    IsolationGlyph {
        id: glyph

        objectName: "sfere-host-glyph"
        anchors.centerIn: parent
        size: Math.round(keystone.radius / glyph.radiusRatio)
        stroke: keystone.metal
        core: keystone.clear
        blades: false
    }

    // The glow under the core: the luminous grey, as bright as the host is
    // lit, fading to nothing just past the ring.
    Shape {
        id: glow

        objectName: "sfere-host-glow"
        anchors.centerIn: parent
        z: -1
        width: keystone.ringRadius * 2.6
        height: width
        opacity: Math.max(0, Math.min(1, keystone.beat))
        antialiasing: true
        Accessible.ignored: true

        ShapePath {
            strokeWidth: -1
            strokeColor: keystone.clear
            fillGradient: RadialGradient {
                centerX: glow.width / 2; centerY: glow.height / 2
                centerRadius: glow.width / 2
                focalX: glow.width / 2; focalY: glow.height / 2
                GradientStop { position: 0; color: keystone.theme.alpha(keystone.luminous, 0.55) }
                GradientStop { position: 0.42; color: keystone.theme.alpha(keystone.luminous, 0.22) }
                GradientStop { position: 1; color: keystone.theme.alpha(keystone.luminous, 0) }
            }

            PathAngleArc {
                centerX: glow.width / 2; centerY: glow.height / 2
                radiusX: glow.width / 2; radiusY: glow.width / 2
                startAngle: 0; sweepAngle: 360
            }
        }
    }

    NetworkSphere {
        id: core

        objectName: "sfere-host-core"
        anchors.centerIn: parent
        width: glyph.coreRadius * 2 / core.radiusShare
        height: width
        colour: keystone.luminous
        character: 0
        lit: keystone.beat
        time: 0
        textureScale: keystone.textureScale
    }

    // One port per network on the ring.
    Repeater {
        model: keystone.ports

        Item {
            id: port

            required property var modelData

            readonly property string network: port.modelData.name
            readonly property bool sealed: port.modelData.sealed === true

            objectName: "sfere-port-" + port.network
            x: keystone.width / 2 + Math.cos(port.modelData.angle) * keystone.ringRadius - width / 2
            y: keystone.height / 2 + Math.sin(port.modelData.angle) * keystone.ringRadius - height / 2
            width: keystone.portSize
            height: keystone.portSize

            Shape {
                anchors.fill: parent
                antialiasing: true

                // An open port: a lit point in the network's colour.
                ShapePath {
                    objectName: "sfere-path-open"
                    strokeWidth: -1
                    strokeColor: keystone.clear
                    fillColor: port.sealed ? keystone.clear
                        : keystone.theme.mix(port.modelData.colour, keystone.theme.textPrimary, 0.5)

                    PathAngleArc {
                        centerX: port.width / 2; centerY: port.height / 2
                        radiusX: port.width * 0.22; radiusY: port.width * 0.22
                        startAngle: 0; sweepAngle: 360
                    }
                }

                ShapePath {
                    strokeColor: port.modelData.colour
                    strokeWidth: 1.3
                    fillColor: keystone.clear

                    PathAngleArc {
                        centerX: port.width / 2; centerY: port.height / 2
                        radiusX: port.width / 2 - 1; radiusY: port.width / 2 - 1
                        startAngle: 0; sweepAngle: 360
                    }
                }

                // A sealed port: the slash across it.
                ShapePath {
                    objectName: "sfere-path-slash"
                    strokeColor: port.sealed ? port.modelData.colour : keystone.clear
                    strokeWidth: 1.3
                    fillColor: keystone.clear
                    startX: port.width * 0.18
                    startY: port.height * 0.82

                    PathLine { x: port.width * 0.82; y: port.height * 0.18 }
                }
            }
        }
    }
}
