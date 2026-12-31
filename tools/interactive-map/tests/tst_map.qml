// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtTest
import ".." as Map
import "../../../roles/host_desktop_common/files/quickshell/hyperlab" as Shell
import "../../../roles/host_desktop_common/files/quickshell/hyperlab/interactive-map/model.js" as Topology

TestCase {
    name: "InteractiveMap"
    when: windowShown
    visible: true
    Component { id: fixture; Map.Main {} }
    Component { id: spyFixture; SignalSpy { signalName: "machineRequested" } }
    Component {
        id: searchFixture
        Shell.InteractiveMapSurface {
            width: 900
            height: 600
            theme: ({palette: {dom_dev: "#5b8cff"}, networkLabel: name => name === "lab" ? "Offline" : name})
            shellState: QtObject {
                property bool machinesAvailable: true
                property string networksStatus: "ready"
                property string machinesSourceState: "ok"
                property int machinesObservedAt: 1
                property var networkInterfaceRates: ({})
                property var networksRows: [
                    {name: "dev", forward: "nat", state: "active"},
                    {name: "lab", forward: "isolated", state: "active"}
                ]
                property var machines: [
                    {name: "dev-workstation", state: "running", runtime_present: true, networks: ["dev"]},
                    {name: "lab-sandbox", state: "paused", runtime_present: true, networks: ["lab"]}
                ]
                function sourceState(source, observed) { return source; }
            }
        }
    }
    Component {
        id: shellFixture
        Window {
            width: 900
            height: 600
            visible: true
            property alias surface: liveMap
            Shell.InteractiveMapSurface {
                id: liveMap
                anchors.fill: parent
                theme: ({palette: {dom_dev: "#5b8cff"}, networkLabel: name => name === "lab" ? "Offline" : name})
                shellState: QtObject {
                    property bool machinesAvailable: true
                    property string networksStatus: "ready"
                    property string machinesSourceState: "ok"
                    property int machinesObservedAt: 1
                    property var networkInterfaceRates: ({dev: {rx: 1200, tx: 0}})
                    property var networksRows: [{name: "dev", forward: "nat", state: "active"}]
                    property var machines: [{
                        name: "dev-workstation", state: "running", runtime_present: true, networks: ["dev"]
                    }]
                    function sourceState(source, observed) { return source; }
                }
            }
        }
    }

    function test_shell_freshness_and_existing_navigation_intent() {
        const window = createTemporaryObject(shellFixture, this);
        verify(window);
        const surface = window.surface;
        tryVerify(() => surface.topology.networks.length === 1);
        surface.select("dev", "");
        const interfaceText = findChild(surface, "map-interface-traffic");
        verify(interfaceText.visible);
        compare(interfaceText.text, "Received (RX) 1.2 kB/s · Sent (TX) 0 B/s");
        const create = findChild(surface, "map-create-machine");
        const createSpy = createTemporaryObject(spyFixture, this,
            {target: surface, signalName: "createRequested"});
        verify(create.visible);
        create.clicked();
        compare(createSpy.count, 1);
        surface.select("dev", "dev-workstation");
        compare(surface.machine.id, "dev-workstation");
        const open = findChild(surface, "map-open-machine");
        verify(open.visible);
        const spy = createTemporaryObject(spyFixture, this);
        spy.target = surface;
        open.clicked();
        compare(spy.count, 1);
        compare(spy.signalArguments[0][0], "dev-workstation");
        surface.shellState.machinesSourceState = "stale";
        compare(surface.machine, undefined);
        verify(!open.visible);
        verify(!create.visible);
        create.clicked();
        compare(createSpy.count, 1);
        compare(interfaceText.text, "Interface traffic unavailable");
        surface.shellState.networksStatus = "unavailable";
        compare(surface.topology.networks.length, 0);
    }

    function test_live_routes_and_attachments() {
        const networks = [{name: "lab", forward: "isolated", state: "active"}];
        const machine = {name: "sample", state: "running", network_source: "live",
                         runtime_present: true, networks: ["lab", "dev"]};
        const declared = Object.assign({}, machine, {name: "defined", network_source: "declared"});
        const inventory = {machines_available: true, runtime_available: true, machines: [machine, declared]};
        const model = Topology.fromInventory(networks, inventory, {dom_lab: "#b184ff"});
        compare(model.demo, false);
        compare(model.networks[0].purpose, "Isolated network");
        compare(model.networks[0].internet, undefined);
        compare(model.networks[0].machines.length, 1);
        compare(model.networks[0].machines[0].networks, ["lab", "dev"]);
        compare(Topology.fromInventory(networks, Object.assign({}, inventory, {runtime_available: false}), {})
            .networks[0].machines.length, 0);
    }

    function test_custom_color_keeps_network_policy_independent() {
        const networks = [{name: "custom", forward: "isolated", visual_color: "#d480ae"},
                          {name: "dev", forward: "nat", visual_color: "#d480ae"},
                          {name: "unknown", visual_color: "url(#fake)"}];
        const rows = Topology.fromInventory(networks, {}, {dom_dev: "#5b8cff"}).networks;
        compare(rows.map(network => network.color), ["#d480ae", "#5b8cff", "#939caa"]);
        compare(rows[0].purpose, "Isolated network");
        compare(rows[0].internet, undefined);
    }

    function test_search_from_a_machine_with_keyboard() {
        const surface = createTemporaryObject(searchFixture, this);
        verify(surface);
        surface.select("dev", "dev-workstation");
        const search = findChild(surface, "map-search");
        const open = findChild(surface, "map-open-machine");
        const noMatch = findChild(surface, "map-search-empty");
        search.forceActiveFocus();
        tryVerify(() => search.activeFocus);

        search.text = "nonexistent";
        verify(noMatch.visible);
        verify(!open.visible);
        keyClick(Qt.Key_Escape);
        compare(search.text, "");
        verify(open.visible);
        compare(surface.machineId, "dev-workstation");

        search.text = "SANDBOX";
        compare(surface.listEntries.length, 1);
        compare(surface.listEntries[0].title, "Offline — lab-sandbox");
        keyClick(Qt.Key_Return);
        compare(search.text, "");
        compare(surface.networkId, "lab");
        compare(surface.machineId, "lab-sandbox");
        verify(open.visible);
    }

    function test_dynamic_layout() {
        const networks = Array.from({length: 16}, (_, index) => ({id: "n" + index}));
        const map = Topology.layout(networks);
        compare(map.stations[0].y, 65);
        compare(map.stations[1].y, 138);
        compare(map.stations[15].network.id, "n15");
        verify(map.height > map.stations[15].y + 27);
    }

    function test_demo_navigation_and_zoom() {
        const surface = createTemporaryObject(fixture, this);
        verify(surface);
        surface.topology = {
            demo: true,
            networks: [{id: "dev", name: "Dev", purpose: "Development",
                        color: "#5b8cff", internet: true,
                        machines: [{id: "arch-dev", name: "Arch Dev", running: true}]}]
        };
        compare(surface.layout.stations.length, 1);
        const search = findChild(surface.contentItem, "map-search");
        const canvas = findChild(surface.contentItem, "map-canvas");
        verify(canvas.visible);
        search.text = "arch";
        verify(!canvas.visible);
        search.clear();
        verify(canvas.visible);
        mouseWheel(canvas, 320, 155, 0, 120, Qt.NoButton, Qt.NoModifier, 0);
        verify(surface.zoom > 1);
        surface.changeZoom(1.7);
        mouseDrag(canvas, 310, 160, -140, 0, Qt.LeftButton, Qt.NoModifier, 20);
        tryVerify(() => canvas.contentX > 0);
        surface.select("dev", "");
        compare(surface.network.name, "Dev");
        surface.select("dev", "arch-dev");
        compare(surface.machine.name, "Arch Dev");
        surface.select("", "");
        compare(surface.network, undefined);
        verify(surface.management);
        surface.management = false;
        surface.changeZoom(900);
        compare(surface.zoom, 2.5);
        surface.changeZoom(0);
        compare(surface.zoom, 0.35);
    }
}
