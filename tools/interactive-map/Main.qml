// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Controls.Basic
import "../../roles/host_desktop_common/files/quickshell/hyperlab/interactive-map" as Interactive
import "../../roles/host_desktop_common/files/quickshell/hyperlab/interactive-map/model.js" as Topology

ApplicationWindow {
    id: preview
    width: 1120
    height: 760
    visible: true
    title: "Custosphera — Interactive Map"
    color: "#12151b"
    property alias topology: map.topology
    property alias network: map.network
    property alias machine: map.machine
    property alias management: map.management
    property alias zoom: map.zoom
    property alias layout: map.layout

    function select(network, machine) { map.select(network, machine); }
    function changeZoom(zoom) { map.changeZoom(zoom); }

    Interactive.MapView {
        id: map
        anchors.fill: parent
    }
    Component.onCompleted: {
        const input = Qt.application.arguments.find(argument => argument.startsWith("file:///"));
        if (!input) {
            map.sourceError = "Open a local inventory with preview.py, or select its design fixture.";
            return;
        }
        const path = input;
        const request = new XMLHttpRequest();
        request.open("GET", path.toString());
        request.onreadystatechange = function() {
            if (request.readyState !== XMLHttpRequest.DONE)
                return;
            try {
                const data = JSON.parse(request.responseText);
                map.topology = data.demo === true ? data
                    : Topology.fromInventory(data.networks, data.inventory, data.palette);
                map.sourceError = data.error || "";
            } catch (error) {
                map.sourceError = "Inventory input could not be read.";
            }
        };
        request.send();
    }

}
