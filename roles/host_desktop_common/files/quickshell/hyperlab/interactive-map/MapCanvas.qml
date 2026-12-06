// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Controls

Item {
    id: graph
    required property var stations
    required property bool management
    required property bool demo
    required property bool showMachineLabels
    signal networkSelected(string networkId)
    signal machineSelected(string networkId, string machineId)

    Rectangle { anchors.fill: parent; color: "#11151b" }
    Canvas {
        id: lines
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d");
            ctx.clearRect(0, 0, width, height);
            ctx.fillStyle = "#26303a";
            for (let x = 10; x < width; x += 16) {
                for (let y = 10; y < height; y += 16)
                    ctx.fillRect(x, y, 1, 1);
            }

            ctx.strokeStyle = "#576475";
            ctx.lineWidth = 1;
            ctx.setLineDash([5, 6]);
            ctx.beginPath();
            ctx.roundedRect(142, 13, width - 157, height - 29, 23, 23);
            ctx.stroke();

            if (graph.demo && !graph.management) {
                ctx.strokeStyle = "#e1d5bc";
                ctx.beginPath();
                ctx.moveTo(105, 250);
                ctx.lineTo(161, 250);
                ctx.moveTo(276, 250);
                ctx.lineTo(347, 250);
                ctx.moveTo(219, 222);
                ctx.lineTo(219, 133);
                ctx.stroke();
            }

            for (const station of graph.stations) {
                const network = station.network;
                const y = station.y;
                // The live model supplies only administrative inventory here.
                // The design fixture is the only mode with hypothetical paths.
                if (graph.management || (graph.demo && network.internet === true)) {
                    ctx.strokeStyle = graph.management ? "#a2c6b0" : network.color;
                    ctx.setLineDash(graph.management ? [4, 5] : [5, 6]);
                    ctx.beginPath();
                    if (graph.management) {
                        ctx.moveTo(276, 104);
                        ctx.bezierCurveTo(340, 104, 346, y, 436, y);
                    } else {
                        ctx.moveTo(347, 250);
                        ctx.bezierCurveTo(375, 250, 361, y, 436, y);
                    }
                    ctx.stroke();
                }

                const count = Math.min(network.machines.length, 3);
                if (count) {
                    ctx.setLineDash([]);
                    ctx.strokeStyle = network.color;
                    ctx.beginPath();
                    ctx.moveTo(576, y);
                    ctx.lineTo(640 + (count - 1) * 64, y);
                    ctx.stroke();
                }
            }
        }
        Connections {
            target: graph
            function onManagementChanged() { lines.requestPaint(); }
            function onStationsChanged() { lines.requestPaint(); }
            function onDemoChanged() { lines.requestPaint(); }
        }
    }

    component FixedNode: Rectangle {
        required property string label
        required property string subtitle
        width: 114
        height: 58
        radius: 11
        color: "#1e252e"
        border.color: "#586575"
        Accessible.role: Accessible.StaticText
        Accessible.name: label + " — " + subtitle
        Column {
            anchors.centerIn: parent
            spacing: 2
            Text { text: parent.parent.label; color: "#e3e5e9"; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
            Text { text: parent.parent.subtitle; color: "#939caa"; font.pixelSize: 11; anchors.horizontalCenter: parent.horizontalCenter }
        }
    }

    FixedNode { x: 19; y: 221; width: 102; label: "Internet"; subtitle: "Outside system" }
    FixedNode { x: 162; y: 221; label: "sys-net"; subtitle: "Planned gateway" }
    FixedNode { x: 162; y: 75; label: "Host"; subtitle: "Management" }

    Repeater {
        model: graph.stations
        Item {
            id: row
            required property var modelData
            readonly property var network: modelData.network
            y: modelData.y - 27
            width: graph.width
            height: 54
            Button {
                id: station
                x: 436
                width: 142
                height: 54
                text: row.network.name
                Accessible.name: row.network.name + " — " + row.network.purpose
                onClicked: graph.networkSelected(row.network.id)
                background: Rectangle {
                    radius: 11
                    color: station.hovered ? "#2a3340" : "#1f252e"
                    border.width: station.visualFocus ? 2 : 1
                    border.color: station.visualFocus ? "#e1d5bc" : "#536071"
                }
                contentItem: Item {
                    Rectangle {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 10
                        height: width
                        radius: width / 2
                        color: row.network.color
                    }
                    Column {
                        x: 26
                        width: parent.width - 39
                        anchors.verticalCenter: parent.verticalCenter
                        Text { width: parent.width; text: row.network.name; color: "#e3e5e9"; font.bold: true; elide: Text.ElideRight }
                        Text { width: parent.width; text: row.network.purpose; color: "#939caa"; font.pixelSize: 10; elide: Text.ElideRight }
                    }
                    Text { text: "›"; color: "#e1d5bc"; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter }
                }
            }

            Repeater {
                model: row.network.machines.slice(0, 3)
                Button {
                    id: machine
                    required property var modelData
                    required property int index
                    readonly property bool grouped: index === 2 && row.network.machines.length > 3
                    x: 623 + index * 64
                    anchors.verticalCenter: parent.verticalCenter
                    width: 34
                    height: width
                    readonly property string observedState: modelData.state
                        || (graph.demo ? (modelData.running ? "Running" : "Stopped") : "State unknown")
                    text: grouped ? "+" + (row.network.machines.length - 2)
                        : (observedState.toLowerCase() === "running" ? "●" : "○")
                    Accessible.name: grouped ? "All Machines in " + row.network.name
                        : modelData.name + " — " + observedState
                    ToolTip.visible: hovered
                    ToolTip.text: Accessible.name
                    onClicked: {
                        if (grouped)
                            graph.networkSelected(row.network.id);
                        else
                            graph.machineSelected(row.network.id, modelData.id);
                    }
                    background: Rectangle {
                        radius: width / 2
                        color: machine.hovered ? "#273342" : "#1f252e"
                        border.width: machine.visualFocus ? 3 : 1
                        border.color: machine.visualFocus ? "#e1d5bc" : row.network.color
                    }
                    contentItem: Text { text: machine.text; color: "#e3e5e9"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    Text {
                        visible: graph.showMachineLabels
                        anchors.top: parent.bottom
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: 60
                        elide: Text.ElideRight
                        horizontalAlignment: Text.AlignHCenter
                        text: machine.grouped ? "More" : machine.modelData.name
                        color: "#e3e5e9"
                        font.pixelSize: 10
                    }
                }
            }
        }
    }
}
