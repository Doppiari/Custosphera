// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick

ShaderEffect {
    property real time: 7
    property real motion: 0
    property point pointer: Qt.point(0, 0)
    readonly property real aspect: width / Math.max(1, height)
    // Match the centred cover crop of the 16:9 host still.
    // The shader measures both its radius and vertical offset in heights.
    readonly property real zoom: Math.max(1, aspect / (16 / 9))
    readonly property real pixel: 1 / Math.max(1, height * zoom)
    readonly property real lift: 0
    readonly property real eyes: 1
    readonly property real lit: 1
    readonly property real pulse: 0
    required property color colour

    fragmentShader: "shaders/guardian.frag.qsb"
}
