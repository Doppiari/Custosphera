// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Controls.Basic

Rectangle {
    id: detail
    property var network
    signal machineSelected(string machineId)
    signal listRequested()
    readonly property int columns: Math.max(1, Math.min(3, Math.floor((width - 32) / 160)))
    readonly property var cards: network ? network.machines.slice(0, columns) : []
    readonly property color networkColor: network ? network.color : "#939caa"
    readonly property real cardWidth: Math.min(210, (width - 44 - (columns - 1) * 12) / columns)

    color: "#171c24"
    radius: 16
    border.color: "#414b59"

    Canvas {
        id: branches
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d");
            ctx.clearRect(0, 0, width, height);
            ctx.strokeStyle = detail.networkColor;
            ctx.lineWidth = 2;
            for (let index = 0; index < detail.cards.length; index++) {
                const end = machineRow.x + index * (detail.cardWidth + 12) + detail.cardWidth / 2;
                const startY = station.y + station.height;
                ctx.beginPath();
                ctx.moveTo(width / 2, startY);
                ctx.bezierCurveTo(width / 2, startY + 38, end, machineRow.y - 38, end, machineRow.y);
                ctx.stroke();
            }
        }
        Connections {
            target: detail
            function onCardsChanged() { branches.requestPaint(); }
            function onNetworkColorChanged() { branches.requestPaint(); }
        }
    }

    Column {
        anchors.top: parent.top
        anchors.topMargin: 20
        anchors.horizontalCenter: parent.horizontalCenter
        spacing: 5
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: detail.network ? detail.network.name : ""
            color: "#e3e5e9"
            font.pixelSize: 24
            font.bold: true
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: detail.network ? detail.network.purpose : ""
            color: "#939caa"
        }
    }

    Rectangle {
        id: station
        y: 82
        anchors.horizontalCenter: parent.horizontalCenter
        width: 52
        height: width
        radius: width / 2
        color: "#202630"
        border.color: detail.networkColor
        border.width: 2
        Rectangle {
            anchors.centerIn: parent
            width: 16
            height: width
            radius: width / 2
            color: detail.networkColor
        }
    }

    Row {
        id: machineRow
        y: 190
        anchors.horizontalCenter: parent.horizontalCenter
        spacing: 12
        onXChanged: branches.requestPaint()
        Repeater {
            model: detail.cards
            Button {
                id: card
                required property var modelData
                readonly property string stateLabel: modelData.state
                    || (modelData.running === undefined ? "State unknown" : (modelData.running ? "Running" : "Stopped"))
                width: detail.cardWidth
                height: 96
                Accessible.name: modelData.name + " — " + stateLabel
                onClicked: detail.machineSelected(modelData.id)
                background: Rectangle {
                    radius: 12
                    color: card.hovered ? "#2a3340" : "#1f252e"
                    border.width: card.visualFocus ? 2 : 1
                    border.color: card.visualFocus ? "#e1d5bc" : detail.networkColor
                }
                contentItem: Column {
                    spacing: 7
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: 20
                        height: 14
                        radius: 2
                        color: "transparent"
                        border.color: detail.networkColor
                    }
                    Text {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: card.modelData.name
                        elide: Text.ElideRight
                        font.bold: true
                        color: "#e3e5e9"
                    }
                    Text {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: card.stateLabel
                        color: "#b1bac8"
                    }
                }
            }
        }
    }

    Button {
        visible: !!detail.network && detail.network.machines.length > detail.cards.length
        anchors.top: machineRow.bottom
        anchors.topMargin: 12
        anchors.horizontalCenter: parent.horizontalCenter
        text: detail.network ? "List all " + detail.network.machines.length + " Machines" : ""
        onClicked: detail.listRequested()
    }
    Label {
        visible: detail.cards.length === 0
        anchors.horizontalCenter: parent.horizontalCenter
        y: 166
        text: "No attached Machines listed."
        color: "#b1bac8"
    }

    Label {
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 13
        anchors.horizontalCenter: parent.horizontalCenter
        text: "Lines show Machine attachments."
        color: "#939caa"
    }
}
