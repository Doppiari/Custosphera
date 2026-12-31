// SPDX-License-Identifier: GPL-3.0-or-later
.pragma library

function layout(networks) {
    return {
        width: 840,
        height: Math.max(500, 48 + networks.length * 73),
        stations: networks.map((network, index) => ({
            network, y: 65 + index * 73
        }))
    };
}

// A declaration is a configuration fact. It cannot prove a forwarding route.
// `label` gives the name shown for a network id; without it the id is shown.
function fromInventory(networks, inventory, palette, label) {
    const shown = label || (name => name);
    const current = inventory.machines_available === true && inventory.runtime_available === true;
    const machines = current && Array.isArray(inventory.machines) ? inventory.machines : [];
    return {
        demo: false,
        inventoryCurrent: current,
        networks: networks.map(row => {
            const canonical = row.name === "host" ? null : palette["dom_" + row.name];
            const custom = row.visual_color;
            const color = typeof canonical === "string" && /^#[0-9a-fA-F]{6}$/.test(canonical) ? canonical
                : typeof custom === "string" && /^#[0-9a-fA-F]{6}$/.test(custom) ? custom : "#939caa";
            return {
                id: row.name,
                name: shown(row.name),
                color: color,
                purpose: row.forward === "isolated" ? "Isolated network" :
                    row.forward === "nat" ? "NAT configured" : "Policy unknown",
                state: row.state,
                forward: row.forward,
                machines: machines.filter(machine => machine.runtime_present === true
                    && machine.network_source !== "declared"
                    && Array.isArray(machine.networks) && machine.networks.includes(row.name))
                    .map(machine => ({
                        id: machine.name, name: machine.display_name || machine.name,
                        state: machine.state, os: machine.os, memory: machine.memory_mb,
                        cpu: machine.vcpus, gpu: machine.gpu,
                        networks: machine.networks.map(name => shown(name))
                    }))
            };
        })
    };
}

function displayRate(bytesPerSecond) {
    if (bytesPerSecond > 0 && bytesPerSecond < 1)
        return "< 1 B/s";
    const units = ["B/s", "kB/s", "MB/s", "GB/s"];
    let unit = 0;
    while (bytesPerSecond >= 1000 && unit < units.length - 1) {
        bytesPerSecond /= 1000;
        unit += 1;
    }
    const value = bytesPerSecond < 10 && unit > 0 ? bytesPerSecond.toFixed(1) : String(Math.round(bytesPerSecond));
    return value + " " + units[unit];
}

function interfaceRateLabel(rates, name) {
    const row = rates && Object.prototype.hasOwnProperty.call(rates, name) ? rates[name] : null;
    if (!row || !Number.isFinite(row.rx) || row.rx < 0 || !Number.isFinite(row.tx) || row.tx < 0)
        return "Interface traffic unavailable";
    return "Received (RX) " + displayRate(row.rx) + " · Sent (TX) " + displayRate(row.tx);
}
