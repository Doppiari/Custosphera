#!/usr/bin/env python3
"""Check the load, the traffic and the rules between networks the shell states.

The shell states them as facts, whatever a page draws with them:

  1. load and traffic are rates ShellState computes between two consecutive
     inventory samples: the first sample, a reset, a changed vCPU count or
     interface set, a long gap, a stale inventory or an invalid object give no
     reading, never 0, and the counters never move the inventory generation;
     a quiet network with two samples does read 0;
  2. ShellState's declared rules equal the flows between two different
     networks that the rendered isolation ruleset accepts: none today.

The real ShellState runs over inert transports, once for the inventory below
and once for each one in `fixtures/shell-inventory-rates.json`, from no Machine
to thirty; the ruleset is rendered from the role's own template. Nothing on the host is read.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil

import jinja2
import yaml

import host_quickshell_runtime_contract as runtime

ROOT = Path(__file__).resolve().parents[1]
INVENTORIES = ROOT / "tests/fixtures/shell-inventory-rates.json"
POLL_NS = 30 * 10**9
# dev-runner starts between the two samples, so it has no load yet; services
# has a running Machine and no traffic at all, which is a reading of 0.
CASE = {
    "id": "two samples",
    "machines": [
        {"name": "clean-desk", "domain": "clean", "state": "shut off", "networks": ["clean"]},
        {"name": "dev-desk", "domain": "dev", "state": "running", "networks": ["dev"]},
        {"name": "dev-runner", "domain": "dev", "state": "running", "networks": ["dev"]},
        {"name": "service-desk", "domain": "services", "state": "running", "networks": ["services"]},
        {"name": "dirty-web", "domain": "dirty", "state": "running", "networks": ["dirty"]},
    ],
    "live": {"loads": {"dev-desk": 0.62, "service-desk": 0.0, "dirty-web": 0.22},
             "traffic": {"dev": 2400000, "services": 0, "dirty": 18000}},
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit("Shell inventory rates contract: " + message)


TEMPLATE = ROOT / "roles/lab_isolation/templates/lab-isolation.nft.j2"
# One forward rule this derivation can read: an optional input and output
# interface name (nft allows one trailing `*`), an optional counter, and a
# verdict. Anything else (a set, a map, an address, a state) is refused.
FORWARD_RULE = re.compile(r'(?:iifname "([\w.-]+\*?)" )?(?:oifname "([\w.-]+\*?)" )?(?:counter )?(accept|drop)')


def matches(pattern: str | None, name: str) -> bool:
    if pattern is None:
        return True
    return name.startswith(pattern[:-1]) if pattern.endswith("*") else name == pattern


def declared_rules(template_text: str | None = None) -> list[dict]:
    """The flows between two different guest networks the ruleset accepts,
    by first match over the rendered forward chain, then its policy."""
    networks = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    guests = networks["network_domains"] + networks["lab_host_networks"]
    lab = next(entry for entry in networks["network_domains"] if entry["forward"] == "isolated")["bridge"]
    template = jinja2.Template(TEMPLATE.read_text() if template_text is None else template_text)
    ruleset = template.render(lab_isolation_guest_networks=guests, lab_isolation_table="inet lab_isolation",
                              lab_isolation_lab_bridge=lab)
    require(ruleset.count("chain forward {") == 1, "the isolation ruleset must have one forward chain")
    forward = ruleset.split("chain forward {", 1)[1].split("\n    }", 1)[0]
    policy = None
    rules = []
    for line in (line.strip() for line in forward.splitlines()):
        if not line or line.startswith("#"):
            continue
        if line.startswith("type "):
            hook = re.fullmatch(r"type filter hook forward priority -?\d+; policy (accept|drop);", line)
            require(hook is not None and policy is None, "the forward chain's hook or policy is unreadable")
            policy = hook[1]
            continue
        rule = FORWARD_RULE.fullmatch(line)
        require(rule is not None, f"a forward rule the derivation of declared rules cannot read: {line}")
        rules.append((rule[1], rule[2], rule[3], line))
    require(policy is not None, "the forward chain has no policy")
    declared = []
    for source in guests:
        for target in guests:
            if source["name"] == target["name"]:
                continue
            verdict, name = policy, "policy " + policy
            for iif, oif, action, line in rules:
                if matches(iif, source["bridge"]) and matches(oif, target["bridge"]):
                    verdict, name = action, line
                    break
            if verdict == "accept":
                declared.append({"from": source["name"], "to": target["name"], "name": name})
    return declared


def derivation_self_test() -> None:
    """The derivation sees an accept only where nft would apply it, and
    refuses what it cannot read."""
    text = TEMPLATE.read_text()
    anchor = "chain forward {\n        type filter hook forward priority -10; policy accept;\n"
    require(text.count(anchor) == 1, "the forward chain's hook line moved")
    early = '        iifname "virbr-dev" oifname "virbr-services" accept\n'
    late = '        iifname "virbr-dev" oifname "virbr-services" accept\n    }\n\n    chain input {'
    found = declared_rules(text.replace(anchor, anchor + early))
    require([(rule["from"], rule["to"]) for rule in found] == [("dev", "services")],
            "an accept before every drop is not seen as declared")
    require(declared_rules(text.replace("\n    }\n\n    chain input {", "\n" + late, 1)) == [],
            "an accept after the matching drop is counted as declared")
    require(declared_rules(text.replace('        iifname "virbr*" oifname "virbr*" counter drop\n', "")
                           .replace('        iifname "{{ a.bridge }}" oifname "{{ b.bridge }}" counter drop\n', "")) != [],
            "with no drop, the accept policy declares nothing")
    for unreadable in ('        iifname { "virbr-dev" } oifname "virbr-services" accept\n',
                       '        iifname @guests oifname "virbr-services" accept\n',
                       '        ip saddr 10.10.3.0/24 oifname "virbr-services" accept\n'):
        try:
            declared_rules(text.replace(anchor, anchor + unreadable))
        except SystemExit:
            continue
        require(False, f"a forward rule the derivation cannot read was ignored: {unreadable.strip()}")


def rows_for(case: dict) -> list[dict]:
    return [dict(runtime.MACHINE_TEMPLATE, name=row["name"], provenance=row["domain"], state=row["state"],
                 networks=row["networks"], network=row["networks"][0], lifecycle="permanent",
                 gpu_relation="none", gpu="", vfio=False)
            for row in case["machines"]]


def samples(case: dict) -> list[dict]:
    """Two consecutive inventory counter samples, 30 s apart, that give the
    case's loads and traffic. A running Machine without a load appears only
    in the second sample (its first poll); a network without a traffic
    reading appears in neither."""
    live = case["live"]
    running = [row for row in case["machines"] if row["state"] == "running"]
    vcpus = runtime.MACHINE_TEMPLATE["vcpus"]
    out = []
    for step in (0, 1):
        machines = {}
        for index, row in enumerate(running):
            start = (index + 3) * 7 * 10**9
            if row["name"] in live["loads"]:
                machines[row["name"]] = {"cpu_time_ns": start + step * round(live["loads"][row["name"]] * 30e9 * vcpus),
                                         "vcpus": vcpus}
            elif step == 1:
                machines[row["name"]] = {"cpu_time_ns": start, "vcpus": vcpus}
        networks = {}
        for name, rate in live["traffic"].items():
            members = sorted(f"{row['name']}/vnet{index}" for index, row in enumerate(running)
                             if name in row["networks"])
            require(members != [], f"{case['id']}: {name} has a traffic reading but no running interface")
            networks[name] = {"rx_bytes": 4000000 + step * round(rate * 30 * 0.75),
                              "tx_bytes": 900000 + step * round(rate * 30 * 0.25), "interfaces": members}
        out.append({"available": True, "sampled_ns": 5 * 10**12 + step * POLL_NS,
                    "machines": machines, "networks": networks})
    return out


READINGS = r'''
            const live = @@LIVE@@;
            const machines = @@MACHINES@@;
            const listed = @@NETWORKS@@;
            const counterSamples = @@SAMPLES@@;
            const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
            check(JSON.stringify(sharedState.networkRules) === JSON.stringify(@@DECLARED@@),
                  "ShellState declares a rule the rendered isolation ruleset does not accept, or misses one");
            function answerInventory(counters) {
                sharedState.applyMachinePayload(JSON.stringify({machines_available: true,
                    machines: sharedState.machines, counters: counters}));
            }
            answerInventory(counterSamples[0]);
            check(Object.keys(sharedState.machineLoad).length === 0
                  && Object.keys(sharedState.networkTraffic).length === 0
                  && Object.keys(sharedState.networkInterfaceRates).length === 0,
                  "the first poll gave a load or a traffic rate");
            const generation = sharedState.machinesGeneration;
            answerInventory(counterSamples[1]);
            check(sharedState.machinesGeneration === generation, "counters moved the inventory generation");
            check(machines.every(name => own(live.loads, name)
                      ? Math.abs(sharedState.machineLoad[name] - live.loads[name]) < 1e-6
                      : !own(sharedState.machineLoad, name)),
                  "a Machine's load differs from its two counter samples");
            check(listed.every(name => own(live.traffic, name)
                      ? Math.abs(sharedState.networkTraffic[name] - live.traffic[name]) < 1e-3
                      : !own(sharedState.networkTraffic, name)),
                  "a network's traffic differs from its two counter samples");
            check(listed.every(name => {
                const expected = live.traffic[name];
                const rate = sharedState.networkInterfaceRates[name];
                return expected === undefined ? rate === undefined
                    : rate !== undefined && Math.abs(rate.rx - expected * 0.75) < 1e-3
                      && Math.abs(rate.tx - expected * 0.25) < 1e-3;
            }), "an interface's received and sent rates differ from its verified sample pair");
'''

RATES = r'''
            // Rates need two samples of the same thing.
            const base = counterSamples[1];
            function again(change) {
                const next = JSON.parse(JSON.stringify(base));
                next.sampled_ns += 30e9;
                change(next);
                answerInventory(counterSamples[1]);
                answerInventory(next);
            }
            again(next => next.machines["dev-desk"].cpu_time_ns -= 1);
            check(!own(sharedState.machineLoad, "dev-desk")
                  && own(sharedState.machineLoad, "dirty-web"),
                  "a CPU counter that fell gave a load");
            again(next => next.machines["dev-desk"].cpu_time_ns += 1e12);
            check(sharedState.machineLoad["dev-desk"] === 1, "a load above all its vCPUs is not read as full");
            again(next => next.machines["dev-desk"].vcpus = 2);
            check(!own(sharedState.machineLoad, "dev-desk"),
                  "a changed vCPU count gave a load");
            again(next => next.networks.dev.interfaces = ["dev-desk/vnet9"]);
            check(!own(sharedState.networkTraffic, "dev")
                  && own(sharedState.networkTraffic, "dirty"),
                  "a changed interface set gave a traffic rate");
            again(next => next.networks.dirty.tx_bytes = 0);
            check(!own(sharedState.networkTraffic, "dirty"),
                  "a traffic counter that fell gave a rate");
            // A network with no interface: nothing observed, no rate.
            const quiet = JSON.parse(JSON.stringify(base));
            quiet.networks.clean = { rx_bytes: 0, tx_bytes: 0, interfaces: [] };
            answerInventory(quiet);
            const quieter = JSON.parse(JSON.stringify(quiet));
            quieter.sampled_ns += 30e9;
            answerInventory(quieter);
            check(!own(sharedState.networkTraffic, "clean")
                  && own(sharedState.networkTraffic, "dev"),
                  "a network with no interface gave a traffic rate");
            again(next => next.sampled_ns += 600e9);
            check(Object.keys(sharedState.machineLoad).length === 0, "a sample after a long gap gave a load");
            again(next => next.sampled_ns -= 60e9);
            check(Object.keys(sharedState.machineLoad).length === 0, "a sample older than the last gave a load");
            for (const broken of [null, {available: false}, Object.assign({}, base, {sampled_ns: -1}),
                                  Object.assign({}, base, {machines: {"dev-desk": {cpu_time_ns: "1", vcpus: 4}}}),
                                  Object.assign({}, base, {networks: {dev: {rx_bytes: 1, tx_bytes: -1, interfaces: []}}})]) {
                answerInventory(counterSamples[1]);
                sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines: sharedState.machines,
                                                                counters: broken}));
                check(Object.keys(sharedState.machineLoad).length === 0
                      && Object.keys(sharedState.networkTraffic).length === 0, "invalid counters gave a reading");
            }
            // A stale inventory: no load, no traffic.
            answerInventory(counterSamples[0]);
            answerInventory(counterSamples[1]);
            check(Object.keys(sharedState.machineLoad).length > 0, "restoring the samples gave no load");
            sharedState.machinesObservedAt = Date.now() - 600000;
            sharedState.observationNow = Date.now();
            check(Object.keys(sharedState.machineLoad).length === 0 && Object.keys(sharedState.networkTraffic).length === 0
                  && Object.keys(sharedState.networkInterfaceRates).length === 0,
                  "a stale inventory kept a load or a traffic rate");
'''


def main() -> int:
    derivation_self_test()
    declared = declared_rules()
    require(declared == [], "the isolation ruleset now accepts a flow between two networks: "
            "ShellState.networkRules must read it from the same data, and this check must change with it")
    runner = shutil.which("qmlscene6") or shutil.which("qmlscene")
    require(runner is not None, "Qt QML runner is required")
    networks = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())["network_domains"]
    inventories = json.loads(INVENTORIES.read_text())["cases"]
    require([case["id"] for case in inventories] == ["no-machines", "five-networks", "thirty", "isolated"],
            "an inventory of the rates is missing")
    thirty = inventories[2]["machines"]
    require(len(thirty) == 30 and sum(row["state"] == "running" for row in thirty) == 12,
            "the thirty fixture must hold 30 Machines, 12 running")
    require(max(load for case in inventories for load in case["live"]["loads"].values()) >= 0.85,
            "no inventory has a Machine under a high load")
    directory = runtime.stage()
    try:
        for case in [CASE, *inventories]:
            body = ((READINGS + (RATES if case is CASE else "")).replace("@@LIVE@@", json.dumps(case["live"]))
                    .replace("@@MACHINES@@", json.dumps([row["name"] for row in case["machines"]]))
                    .replace("@@NETWORKS@@", json.dumps([entry["name"] for entry in networks]))
                    .replace("@@SAMPLES@@", json.dumps(samples(case)))
                    .replace("@@DECLARED@@", json.dumps(declared)))
            source, messages = runtime.scenario_source(1920, 1080, rows_for(case), body)
            runtime.run(runner, directory, case["id"], source, messages)
    finally:
        shutil.rmtree(directory)
    print("Shell inventory rates contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
