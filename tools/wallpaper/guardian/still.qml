// SPDX-License-Identifier: GPL-3.0-or-later
// One still frame of the original Guardian, for the static wallpapers.
// tools/wallpaper/render_guardian_stills.py runs it with qml6 and passes
// --width= --height= --colour= --eyes= --lit= --scale= --centre= --out=.
// scale sizes the Guardian against the frame; centre puts its sphere at that
// fraction of the frame's height. Motion is off: a still is the reduced-motion
// form, and time only fixes the frame.
import QtQuick
import QtQuick.Window

Window {
    id: frame

    function option(name, fallback) {
        const prefix = "--" + name + "=";
        const found = Qt.application.arguments.find(argument => argument.startsWith(prefix));
        return found === undefined ? fallback : found.substring(prefix.length);
    }

    readonly property real scale: Number(option("scale", "1"))
    readonly property real centre: Number(option("centre", "0.575"))
    readonly property string out: option("out", "")

    width: Number(option("width", "1920"))
    height: Number(option("height", "1080"))
    visible: true
    color: "#07090d"

    ShaderEffect {
        anchors.fill: parent

        // The original draws its sphere 0.075 frame heights below the middle.
        property real zoom: frame.scale
        property real lift: -0.075 - (0.5 - frame.centre) / frame.scale
        property real time: 7.0
        property real aspect: width / height
        property real eyes: Number(frame.option("eyes", "1"))
        property real lit: Number(frame.option("lit", "1"))
        property real motion: 0
        property real pulse: 0
        property real pixel: 1 / height
        property point pointer: Qt.point(0, 0)
        property color colour: frame.option("colour", "#c8ced6")
        fragmentShader: "shaders/guardian.frag.qsb"
    }

    Timer {
        interval: 1200
        running: frame.out !== ""
        onTriggered: frame.contentItem.grabToImage(result => {
            Qt.exit(result.saveToFile(frame.out) ? 0 : 3);
        })
    }
}
