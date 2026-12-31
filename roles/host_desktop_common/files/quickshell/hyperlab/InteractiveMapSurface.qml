// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import "interactive-map"
import "interactive-map/model.js" as Topology

MapView {
    id: surface
    required property var shellState
    required property var theme
    readonly property bool machinesCurrent: shellState.machinesAvailable
        && shellState.sourceState(shellState.machinesSourceState, shellState.machinesObservedAt) === "ok"
    readonly property bool networksCurrent: shellState.networksStatus === "ready"

    inventoryCaption: "Host inventory"
    machineNavigation: machinesCurrent && networksCurrent
    machineCreationAvailable: machinesCurrent && networksCurrent
    interfaceRates: visible && networksCurrent && machinesCurrent ? shellState.networkInterfaceRates : ({})
    sourceError: networksCurrent ? "" : (shellState.networksStatus === "empty"
        ? "No networks listed." : "Network inventory unavailable.")
    topology: Topology.fromInventory(
        visible && networksCurrent ? shellState.networksRows : [],
        {
            machines_available: machinesCurrent,
            runtime_available: machinesCurrent,
            machines: visible && machinesCurrent ? shellState.machines : []
        },
        theme.palette,
        name => theme.networkLabel(name)
    )
}
