// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "model.js" as Topology

Pane {
    id: view
    padding: 0
    background: Rectangle { color: "#12151b" }
    palette.windowText: "#e3e5e9"
    palette.buttonText: "#e3e5e9"
    palette.text: "#e3e5e9"
    palette.base: "#1e252e"
    palette.button: "#1f252e"
    palette.highlight: "#e1d5bc"
    palette.highlightedText: "#12151b"
    property var topology: ({demo: false, networks: [], inventoryCurrent: false})
    property string networkId: ""
    property string machineId: ""
    property bool management: true
    property bool listMode: false
    property real zoom: 1
    property string sourceError: ""
    property string inventoryCaption: "Read-only inventory snapshot"
    property bool machineNavigation: false
    property bool machineCreationAvailable: false
    property var interfaceRates: ({})
    signal machineRequested(string machineId)
    signal createRequested()
    readonly property var layout: Topology.layout(topology.networks)
    readonly property var network: topology.networks.find(item => item.id === networkId)
    readonly property var machine: network ? network.machines.find(item => item.id === machineId) : undefined
    readonly property string searchTerm: search.text.trim().toLowerCase()
    readonly property var listEntries: {
        const matches = text => String(text).toLowerCase().includes(view.searchTerm);
        if (view.searchTerm) {
            const entries = [];
            for (const network of view.topology.networks) {
                if (matches(network.name) || matches(network.id))
                    entries.push({network: network.id, machine: "", title: network.name});
                for (const machine of network.machines) {
                    if (matches(machine.name))
                        entries.push({network: network.id, machine: machine.id,
                            title: network.name + " — " + machine.name});
                }
            }
            return entries;
        }
        if (view.machine)
            return [];
        if (view.network)
            return view.network.machines.map(machine => ({network: view.network.id,
                machine: machine.id, title: machine.name}));
        return view.topology.networks.map(network => ({network: network.id, machine: "", title: network.name}));
    }

    function select(network, machine) {
        networkId = network;
        machineId = machine;
        if (network.length)
            navigation.focusSelected();
    }

    function openEntry(entry) {
        search.clear();
        view.select(entry.network, entry.machine);
    }

    function changeZoom(next) {
        zoom = Math.max(0.35, Math.min(2.5, next));
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10
        RowLayout {
            id: navigation
            function focusSelected() { networkBack.forceActiveFocus(); }
            Label { text: "Interactive Map"; font.pixelSize: 22; font.bold: true }
            Item { Layout.fillWidth: true }
            Label { text: view.topology.demo ? "Design fixture · simulated" : view.inventoryCaption; color: "#e1d5bc" }
        }
        Flow {
            Layout.fillWidth: true
            spacing: 6
            Button {
                text: "Host management"
                checkable: true
                checked: view.management
                onClicked: view.management = true
            }
            Button {
                text: "Internet paths"
                checkable: true
                checked: !view.management
                onClicked: view.management = false
            }
            Button {
                visible: !view.machine && !view.searchTerm
                text: view.listMode ? "Show map" : "List view"
                onClicked: view.listMode = !view.listMode
            }
            Button {
                objectName: "map-create-machine"
                visible: view.machineCreationAvailable && !view.machine && !view.searchTerm
                text: "Create a Machine"
                onClicked: {
                    if (view.machineCreationAvailable)
                        view.createRequested();
                }
            }
            Button { visible: canvas.visible; text: "Zoom out"; onClicked: view.changeZoom(view.zoom / 1.15) }
            Button { visible: canvas.visible; text: "Zoom in"; onClicked: view.changeZoom(view.zoom * 1.15) }
            Button {
                visible: canvas.visible
                text: "Fit map"
                onClicked: {
                    view.changeZoom(Math.min(canvas.width / view.layout.width, canvas.height / view.layout.height));
                    canvas.contentX = 0;
                    canvas.contentY = 0;
                }
            }
            Button {
                visible: canvas.visible
                text: "Reset view"
                onClicked: { view.zoom = 1; canvas.contentX = 0; canvas.contentY = 0; }
            }
        }
        TextField {
            id: search
            objectName: "map-search"
            Layout.fillWidth: true
            placeholderText: "Search networks and Machines"
            placeholderTextColor: "#939caa"
            color: "#e3e5e9"
            Accessible.name: placeholderText
            onAccepted: {
                if (view.searchTerm && view.listEntries.length === 1)
                    view.openEntry(view.listEntries[0]);
            }
            Keys.onEscapePressed: event => {
                if (search.text.length)
                    search.clear();
                else
                    event.accepted = false;
            }
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: "#b1bac8"
            text: view.sourceError || (view.management ?
                "Dashed jade · managed network inventory. Solid · Machine attachment." :
                (view.topology.demo ? "Dashed paths · planned topology in the design fixture." :
                    "sys-net · planned. Internet paths unverified."))
        }
        RowLayout {
            visible: !!view.network && !view.searchTerm
            Button { id: networkBack; text: "Overview"; onClicked: { view.select("", ""); search.forceActiveFocus(); } }
            Button {
                visible: !!view.machine
                text: view.network ? view.network.name : ""
                onClicked: view.select(view.networkId, "")
            }
            Label { text: view.machine ? view.machine.name : (view.network ? view.network.name : "") }
        }
        Label {
            objectName: "map-interface-traffic"
            visible: !!view.network && !view.machine && !view.topology.demo && !view.searchTerm
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: "#b1bac8"
            text: view.network ? Topology.interfaceRateLabel(view.interfaceRates, view.network.id) : ""
        }
        Flickable {
            id: canvas
            objectName: "map-canvas"
            visible: !view.network && !view.listMode && !view.searchTerm
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            acceptedButtons: Qt.LeftButton
            contentWidth: view.layout.width * view.zoom
            contentHeight: view.layout.height * view.zoom
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            ScrollBar.horizontal: ScrollBar {}
            WheelHandler {
                onWheel: event => {
                    const vertical = event.angleDelta.y || event.pixelDelta.y;
                    if (vertical !== 0)
                        view.changeZoom(view.zoom * (vertical > 0 ? 1.12 : 1 / 1.12));
                }
            }
            MapCanvas {
                width: view.layout.width
                height: view.layout.height
                transformOrigin: Item.TopLeft
                scale: view.zoom
                stations: view.layout.stations
                management: view.management
                demo: view.topology.demo
                showMachineLabels: view.zoom >= 1.25
                onNetworkSelected: id => view.select(id, "")
                onMachineSelected: (networkId, machineId) => view.select(networkId, machineId)
            }
        }
        NetworkDetail {
            id: networkDetail
            visible: !!view.network && !view.machine && !view.listMode && !view.searchTerm
                && view.height >= 585 && (view.topology.demo || view.topology.inventoryCurrent)
            Layout.fillWidth: true
            Layout.fillHeight: true
            network: view.network
            onMachineSelected: machineId => view.select(view.networkId, machineId)
            onListRequested: view.listMode = true
        }
        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: !canvas.visible && !networkDetail.visible
            ColumnLayout {
                width: Math.min(view.width - 70, 760)
                spacing: 8
                Label {
                    visible: !!view.network && !view.searchTerm
                    text: view.machine ? view.machine.name : (view.network ? view.network.purpose : "")
                    color: "#e3e5e9"
                    font.pixelSize: view.machine ? 22 : 14
                    font.bold: !!view.machine
                }
                Label {
                    visible: !!view.machine && !view.searchTerm
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: {
                        const machine = view.machine;
                        if (!machine)
                            return "";
                        const facts = [machine.os, machine.state || (view.topology.demo
                            ? (machine.running ? "Running · fixture" : "Stopped · fixture") : "State unknown")];
                        if (Number.isInteger(machine.cpu))
                            facts.push(machine.cpu + " vCPU");
                        if (Number.isInteger(machine.memory))
                            facts.push(machine.memory + " MiB");
                        if (machine.networks && machine.networks.length)
                            facts.push("Attachments: " + machine.networks.join(", "));
                        return facts.filter(Boolean).join("  ·  ");
                    }
                }
                Button {
                    objectName: "map-open-machine"
                    visible: view.machineNavigation && !!view.machine && !view.searchTerm
                    text: "Open Machine"
                    onClicked: view.machineRequested(view.machineId)
                }
                Repeater {
                    model: view.listEntries
                    Button {
                        required property var modelData
                        Layout.fillWidth: true
                        text: modelData.title
                        onClicked: view.openEntry(modelData)
                    }
                }
                Label {
                    visible: !!view.network && !view.machine && !view.network.machines.length && !view.searchTerm
                    text: view.topology.demo || view.topology.inventoryCurrent
                        ? "No attached Machines listed." : "Machine inventory unavailable."
                }
                Label {
                    visible: !view.network && !view.topology.networks.length && !view.searchTerm && !view.sourceError
                    text: "Network inventory unavailable."
                }
                Label {
                    objectName: "map-search-empty"
                    visible: !!view.searchTerm && !view.listEntries.length
                    text: "No matching networks or Machines."
                }
            }
        }
    }
}
