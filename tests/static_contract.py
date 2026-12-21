#!/usr/bin/env python3
"""Fast, host-independent invariants for the public pipeline contract."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]


class OnceLoader(yaml.SafeLoader):
    """Refuse a mapping that states a key twice.

    The plain loader keeps the last value without a word, so a profile with
    two host margins would pass every check below as whichever came last.
    This check is this contract's own: it does not rely on the loader the
    resolver uses at a start.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        mapping = super().construct_mapping(node, deep=deep)
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate mapping key {key!r}", key_node.start_mark)
            seen.add(key)
        return mapping


def load_mapping(path: Path, errors: list[str]) -> dict[str, Any]:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=OnceLoader)  # noqa: S506 - a SafeLoader subclass
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        errors.append(f"{path.relative_to(ROOT)} cannot be parsed: {exc}")
        return {}
    if not isinstance(data, dict):
        errors.append(f"{path.relative_to(ROOT)} root must be a mapping")
        return {}
    return data


def role_name(entry: Any) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return str(entry.get("role"))
    return "<invalid>"


def shared_rule_answers(root: Path, profiles: dict[str, Any]) -> list[list[str]] | str:
    """What the probe's filter selects on no device at all, then on the Nitro."""
    path = root / "roles/hardware_probe/filter_plugins/host_profiles.py"
    # The filter finds the shared rule beside itself, as under Ansible.
    namespace: dict[str, Any] = {"__name__": "host_profiles", "__file__": str(path)}
    try:
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)  # noqa: S102
        rule = namespace["FilterModule"]().filters()["matching_host_profiles"]
        return [rule(profiles, detected) for detected in ([], ["8086:9bc4", "10de:2520", "10de:228e"])]
    except (OSError, SyntaxError, KeyError, ValueError) as exc:
        return f"{type(exc).__name__}: {exc}"


def collect_errors(root: Path = ROOT) -> list[str]:
    global ROOT
    ROOT = root.resolve()
    errors: list[str] = []

    def check(ok: bool, message: str) -> None:
        if not ok:
            errors.append(message)

    hardware_path = ROOT / "group_vars/all/hardware.yml"
    networks_path = ROOT / "group_vars/all/networks.yml"
    bricks_path = ROOT / "group_vars/all/bricks.yml"
    looking_contract_path = ROOT / "group_vars/all/looking-glass.yml"
    runtime_identity_path = ROOT / "host_vars/localhost.yml"
    hardware = load_mapping(hardware_path, errors)
    networks = load_mapping(networks_path, errors)
    bricks = load_mapping(bricks_path, errors)
    looking_contract = load_mapping(looking_contract_path, errors)
    runtime_identity = load_mapping(runtime_identity_path, errors)

    check(
        runtime_identity == {
            "hyperlab_qemu_user_declared": "libvirt-qemu",
            "hyperlab_qemu_group_declared": "libvirt-qemu",
            "hyperlab_swtpm_user_declared": "tss",
            "hyperlab_swtpm_group_declared": "tss",
        },
        "localhost must declare the reviewed Arch libvirt and swtpm identities",
    )

    check(hardware.get("host_profile") == "auto", "physical laptop selector must be host_profile: auto")
    check("host_profiles" in hardware, "physical laptop profiles must be named host_profiles")
    check("device_profile" not in hardware, "device_profile belongs to VM specs, never host hardware")
    check("hardware_profile" not in hardware_path.read_text(), "legacy hardware_profile key must not return")

    profiles = hardware.get("host_profiles", {})
    laptops = {name for name, profile in profiles.items() if profile.get("gpu_passthrough", True) is not False}
    check(laptops == {"nitro-3060", "predator-3070"}, "both reviewed laptop profiles must exist")
    # ADR 0052: the one profile without GPU passthrough names no VFIO IDs.
    without_gpu = set(profiles) - laptops
    check(without_gpu == {"no-gpu-passthrough"}, "only no-gpu-passthrough may pass no GPU through")
    for name in without_gpu:
        check(profiles[name].get("vfio_ids") == [] and profiles[name].get("gpu_passthrough") is False,
              f"{name} must say gpu_passthrough: false and name no VFIO IDs")
    for name, profile in profiles.items():
        vfio_ids = profile.get("vfio_ids", [])
        check(len(vfio_ids) == 2 or name in without_gpu, f"{name} must bind GPU and HDMI audio")
        check(all(re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", str(x)) for x in vfio_ids), f"bad PCI ID in {name}")
        check("desktop" in profile, f"{name} must declare per-machine input")
        memory = profile.get("memory", {})
        expected_memory = {
            "host_reserved_mb", "host_headroom_mb", "qemu_overhead_per_domain_mb", "services_reserved_mb",
            "vfio_fixed_overhead_mb", "max_auto_memory_mb", "standard_overcommit_ratio",
        }
        check(memory.get("host_headroom_mb") == (3072 if name in laptops else 2048),
              f"{name} must keep the reviewed host headroom available")
        check(set(memory) == expected_memory, f"{name} must declare the complete memory budget contract")
        for key in expected_memory - {"standard_overcommit_ratio"}:
            check(isinstance(memory.get(key), int) and memory.get(key, -1) >= 0, f"{name}.{key} must be a non-negative integer")
        ratio = memory.get("standard_overcommit_ratio")
        check(isinstance(ratio, (int, float)) and not isinstance(ratio, bool), f"{name} overcommit ratio must be numeric")
        if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
            check(1.0 <= float(ratio) <= 2.0, f"{name} overcommit ratio must stay between 1.0 and 2.0")
        check("memory_total_mb" not in profile, f"{name} must not hardcode a RAM total")
        check("status" not in profile, f"{name} must not carry an evidence status: arch-hypervisor-lab owns it (ADR 0006)")

    image_schema = load_mapping(ROOT / "schemas/image-manifest.v1.yml", errors)
    spec_schema = load_mapping(ROOT / "schemas/vm-spec.v1.yml", errors)
    image_schema_text = (ROOT / "schemas/image-manifest.v1.yml").read_text()
    spec_schema_text = (ROOT / "schemas/vm-spec.v1.yml").read_text()
    check("device_profile" in image_schema_text and "host_profile" not in image_schema_text, "image defaults must use device_profile only")
    check("device_profile" in spec_schema_text and "host_profile" not in spec_schema_text, "VM specs must use device_profile only")
    check("min_items" in spec_schema_text and "unique_items" in spec_schema_text, "schema vocabulary must constrain lists")
    check("instance_policy" in image_schema.get("fields", {}), "image schema must make instance policy explicit")
    spec_fields = spec_schema.get("fields", {})
    check(spec_fields.get("lifecycle", {}).get("enum") == ["disposable", "permanent"], "VM spec schema must enumerate exactly the two lifecycles")
    check(spec_fields.get("device_profile", {}).get("enum") == ["standard", "vfio"], "VM spec schema must enumerate exactly the two device profiles")
    resources = spec_fields.get("resources", {}).get("fields", {})
    check(resources.get("memory_mb", {}).get("type") == "int_or_auto", "VM spec memory must stay resolvable from the live host budget")

    domains = networks.get("network_domains", [])
    check([d.get("name") for d in domains] == ["clean", "dirty", "dev", "lab", "services"], "domain order/coverage drift")
    check([d.get("name") for d in domains if d.get("forward") == "isolated"] == ["lab"], "lab must be the only isolated domain")
    trust_levels = networks.get("gpu_trust_levels", {})
    domain_profiles = networks.get("gpu_domain_profiles", {})
    check(
        "services" not in trust_levels,
        "services must not become a GPU handoff contamination class",
    )
    check(
        set(domain_profiles)
        == {
            "win11clean-valley",
            "arch-dev-vfio",
            "win11dirty-disposable",
            "arch-gaming-clean",
            "arch-gaming-dirty",
        },
        "reviewed VFIO domain map drift",
    )
    check(set(domain_profiles.values()) <= set(trust_levels), "every VFIO domain must map to a reviewed GPU trust level")
    check(
        "services" not in domain_profiles.values(),
        "services must not be used as a GPU handoff contamination class",
    )
    for vm_name, handoff_profile in domain_profiles.items():
        spec_path = ROOT / "vm-specs" / f"{vm_name}.yml"
        spec = load_mapping(spec_path, errors)
        check(
            spec.get("device_profile") == "vfio",
            f"{vm_name} must remain a VFIO spec",
        )
        declared_handoff = spec.get("gpu_handoff_profile")
        if declared_handoff is None:
            check(
                spec.get("network_profile") == handoff_profile,
                f"{vm_name} legacy GPU handoff fallback drift",
            )
        else:
            check(
                declared_handoff == handoff_profile,
                f"{vm_name} GPU handoff profile drift",
            )
        check(
            spec.get("looking_glass") is True,
            f"{vm_name} fixture must request Looking Glass",
        )
    rotation = (ROOT / "roles/gpu_handoff/templates/rotation.j2").read_text()
    domain_allowlist = (ROOT / "roles/gpu_handoff/templates/domains.j2").read_text()
    gpu_tasks = (ROOT / "roles/gpu_handoff/tasks/main.yml").read_text()
    gpu_hook = (ROOT / "roles/gpu_handoff/files/qemu").read_text()
    check("gpu_trust_levels.items()" in rotation, "GPU trust rotation must render security-domain levels")
    check("gpu_domain_profiles.items()" not in rotation, "GPU trust rotation must not embed VM names")
    check("gpu_domain_profiles.items()" in domain_allowlist, "GPU domain allowlist must render exact VM names")
    check("/etc/gpu-handoff/domains" in gpu_tasks, "GPU handoff role must install the exact domain allowlist")
    check("GPU_HANDOFF_DOMAINS" in gpu_hook, "GPU hook must consume the exact domain allowlist")

    foundation = yaml.safe_load((ROOT / "playbooks/foundation.yml").read_text())
    foundation_roles = [role_name(x) for x in foundation[0]["roles"]]
    check(
        foundation_roles == [
            "base", "hardware_probe", "kvm_host", "vfio_boot",
            "network_domains", "lab_isolation", "gpu_handoff", "brick_guard",
            "bootstrap_storage", "brick_guard", "image_store",
        ],
        "foundation role order drift",
    )
    lab = yaml.safe_load((ROOT / "playbooks/lab.yml").read_text())
    check(lab[0].get("import_playbook") == "foundation.yml", "lab must import the complete foundation first")
    lab_entries = lab[1]["roles"]
    lab_roles = [role_name(x) for x in lab_entries]

    check(
        lab_roles
        == [
            "host_desktop_common",
            "brick_guard",
            "host_desktop_sway",
            "brick_guard",
            "looking_glass",
        ],
        "lab cockpit role order drift",
    )

    check(
        isinstance(lab_entries[1], dict)
        and lab_entries[1].get("role") == "brick_guard"
        and lab_entries[1].get("vars", {}).get("brick_guard_brick")
        == "host_desktop_sway",
        "lab Sway prerequisite guard drift",
    )

    check(
        isinstance(lab_entries[3], dict)
        and lab_entries[3].get("role") == "brick_guard"
        and lab_entries[3].get("vars", {}).get("brick_guard_brick")
        == "looking_glass",
        "lab Looking Glass prerequisite guard drift",
    )

    vfio_defaults = (ROOT / "roles/vfio_boot/defaults/main.yml").read_text()
    vfio_tasks = (ROOT / "roles/vfio_boot/tasks/main.yml").read_text()
    check("hardware_probe_vfio_ids_csv" not in vfio_defaults, "vfio defaults must not embed cross-role facts")
    # One VFIO entry and its AppArmor twin; tests/apparmor_boot_contract.py
    # holds the twin identical to it but for the lsm= group (ADR 0037).
    check(vfio_defaults.count("bind_vfio_devices: true") == 2
          and "file: Arch-Linux-Hardened-Vfio-AppArmor.conf" in vfio_defaults,
          "only the VFIO boot profile and its AppArmor twin may request VFIO binding")
    check("default Arch-Linux-Hardened-Vfio.conf" in vfio_tasks, "the managed loader default must be VFIO")

    hardware_main = (ROOT / "roles/hardware_probe/tasks/main.yml").read_text()
    hardware_tasks = hardware_main + (ROOT / "roles/hardware_probe/tasks/select.yml").read_text()
    check("lspci" in hardware_tasks and "-Dn" in hardware_tasks, "hardware probe must use numeric PCI discovery")
    check("- name: Leave the evidence needed to add an unknown machine\n      when: host_profile == 'auto'\n"
          in hardware_main, "unknown-machine rescue must be limited to automatic selection")
    matching = [task["ansible.builtin.set_fact"]["hardware_probe_matches"]
                for task in yaml.safe_load((ROOT / "roles/hardware_probe/tasks/select.yml").read_text())
                if "hardware_probe_matches" in task.get("ansible.builtin.set_fact", {})]
    check(matching == ["{{ host_profiles | matching_host_profiles(hardware_probe_detected_ids) }}"],
          "automatic selection must use the rule it shares with the installer")
    check(shared_rule_answers(ROOT, profiles) == [[], ["nitro-3060"]],
          "automatic selection must never consider a profile without GPU passthrough")
    check("Unknown host_profile={{ host_profile }}" in hardware_tasks, "explicit unknown host profile must keep its own error")
    check("requested_host_profile:" in hardware_tasks, "unknown report must name the requested host profile")
    check("gpu_pci:" in hardware_tasks and "gpu_audio_pci:" in hardware_tasks and "cpu_threads:" in hardware_tasks, "preflight report must collect PCI addresses and CPU threads")
    check("hardware_probe_vfio_devices" in hardware_tasks, "preflight must retain the ID-to-address mapping")

    kvm_packages = load_mapping(ROOT / "roles/kvm_host/defaults/main.yml", errors).get(
        "kvm_host_packages", []
    )
    check(
        "swtpm" in kvm_packages,
        "the KVM foundation must create the swtpm runtime identity before image_store",
    )

    guest_packages = load_mapping(ROOT / "group_vars/all/guest.yml", errors).get(
        "guest_required_packages", []
    )
    check(
        {
            "qemu-ui-spice-core",
            "qemu-chardev-spice",
            "qemu-audio-spice",
        } <= set(guest_packages),
        "SPICE guests require the complete split QEMU UI, chardev and audio modules",
    )

    network_tasks = (ROOT / "roles/network_domains/tasks/main.yml").read_text()
    check("net-dumpxml --inactive" in network_tasks, "network drift must compare persistent XML")
    check("network_domains_reconcile" in network_tasks, "network role must reconcile changed definitions")
    check("network_domains_restart_changed" in network_tasks, "active network restart must be explicit")
    check("net-define" in network_tasks, "network reconciliation must update persistent XML with virsh net-define")
    check("command: define" not in network_tasks, "virt_net define must not silently skip existing networks")

    looking_tasks = (ROOT / "roles/looking_glass/tasks/main.yml").read_text()
    looking_task_items = yaml.safe_load(looking_tasks)
    looking_handlers = (ROOT / "roles/looking_glass/handlers/main.yml").read_text()
    looking_defaults = load_mapping(ROOT / "roles/looking_glass/defaults/main.yml", errors)
    check("stat.ischr" in looking_tasks, "kvmfr must be verified as a character device")
    check("modprobe -r kvmfr" not in looking_handlers, "kvmfr resize must not use a blind unload handler")
    check("looking_glass_kvmfr_size_tool" in looking_tasks, "kvmfr host resize must inspect the loaded device through the ioctl tool")
    check("looking_glass_kvmfr_reload_required" in looking_tasks, "kvmfr host resize must distinguish config text changes from runtime size changes")
    check("modinfo" in looking_tasks and "{{ ansible_kernel }}" in looking_tasks, "kvmfr reload must resolve the module for the running kernel")
    check("fuser" in looking_tasks, "kvmfr reload must refuse a live device user")
    looking_kvmfr_unload = next(
        (
            task
            for task in looking_task_items
            if task.get("name")
            == "Unload kvmfr only for a verified runtime size change"
        ),
        {},
    )
    check(
        looking_kvmfr_unload.get("when")
        == "looking_glass_kvmfr_reload_required | bool"
        and looking_kvmfr_unload.get("community.general.modprobe", {}).get("state")
        == "absent",
        "kvmfr reload must be explicit and runtime-gated",
    )
    check("rev-parse" in looking_tasks and "resolved_commit:" in looking_tasks, "Looking Glass stamp must record the resolved full SHA")
    check("--abbrev=10" in looking_tasks, "Looking Glass build identity must use the client's ten-digit SHA abbreviation")
    lg_commit = str(looking_contract.get("hyperlab_looking_glass_commit", ""))
    lg_build = str(looking_contract.get("hyperlab_looking_glass_build", ""))
    check(re.fullmatch(r"[0-9a-f]{40}", lg_commit) is not None, "Looking Glass checkout pin must be the reviewed full commit")
    check(lg_build.endswith(lg_commit[:10]), "Looking Glass build string must end with the reviewed ten-digit commit selector")
    check(looking_defaults.get("looking_glass_commit") == "{{ hyperlab_looking_glass_commit }}", "Looking Glass role must consume the shared commit")
    check(looking_defaults.get("looking_glass_build") == "{{ hyperlab_looking_glass_build }}", "Looking Glass role must consume the shared build")
    check(looking_contract.get("hyperlab_looking_glass_device") == "/dev/kvmfr0", "reviewed Looking Glass transport must remain kvmfr0")
    check(looking_contract.get("hyperlab_looking_glass_spice_socket_dir") == "/run/hyperlab-spice", "VFIO SPICE must use the reviewed private runtime socket directory")
    check(
        looking_contract.get("hyperlab_looking_glass_spice_host") == "127.0.0.1",
        "legacy VFIO planner SPICE host compatibility value must remain loopback during phase 1",
    )
    check(
        looking_contract.get("hyperlab_looking_glass_spice_port") == 5900,
        "legacy VFIO planner SPICE port compatibility value must remain 5900 until phase 2",
    )

    client = (ROOT / "roles/looking_glass/templates/client.ini.j2").read_text().splitlines()
    check(not any(line.startswith("#") for line in client), "Looking Glass B7 comments must use semicolons")
    check(any(line == "port={{ looking_glass_spice_port }}" for line in client), "legacy SPICE compatibility port must remain templated")
    check(any(line == "captureOnly=yes" for line in client), "Looking Glass input must be disabled outside capture mode")
    check(any(line == "releaseKeysOnFocusLoss=yes" for line in client), "Looking Glass must release held keys on focus loss")

    guest_template = (ROOT / "roles/guest/templates/domain.xml.j2").read_text()
    check(
        '<seclabel model="dac" relabel="no"/>' in guest_template,
        "managed disks must refuse libvirt DAC relabel of sealed backing chains",
    )
    check("<hostdev" in guest_template and "managed=\"yes\"" in guest_template, "VFIO XML must use managed PCI hostdevs")
    check("qemu:commandline" in guest_template and "guest_vfio.looking_glass_device" in guest_template, "VFIO XML must use the reviewed kvmfr command line")
    check(
        'listen type="socket"' in guest_template
        and "hyperlab_looking_glass_spice_socket_dir" in guest_template,
        "VFIO XML must use a per-domain UNIX SPICE endpoint",
    )
    check(
        '<sound model="ich9">' in guest_template
        and '<codec type="output"/>' in guest_template
        and '<codec type="duplex"/>' not in guest_template
        and '<audio id="1"/>' in guest_template
        and '<audio id="1" type="spice"/>' in guest_template,
        "managed SPICE domains must expose an ICH9 playback-only sound device",
    )

    guest_defaults = load_mapping(
        ROOT / "roles/guest/defaults/main.yml",
        errors,
    )
    guest_vfio_tasks = (
        ROOT / "roles/guest/tasks/vfio.yml"
    ).read_text()
    kvmfr_size_tool = (
        ROOT / "tools/kvmfr_size.py"
    ).read_text()
    check(
        guest_defaults.get("guest_kvmfr_size_tool")
        == "{{ guest_repository_root }}/tools/kvmfr_size.py",
        "guest role must use the versioned kvmfr size probe",
    )
    check(
        "KVMFR_DMABUF_GETSIZE" in kvmfr_size_tool
        and "fcntl.ioctl" in kvmfr_size_tool,
        "kvmfr runtime size must come from the device ioctl",
    )
    check(
        "/sys/module/kvmfr/parameters/static_size_mb"
        not in guest_vfio_tasks,
        "guest VFIO must not read the hidden kvmfr module parameter",
    )
    check(
        "guest_kvmfr_size_tool" in guest_vfio_tasks
        and "1024 * 1024" in guest_vfio_tasks,
        "guest VFIO must compare runtime bytes with the XML MiB contract",
    )

    check(
        '<ps2 state="off"/>' in guest_template
        and "guest_plan.device_profile == 'vfio'" in guest_template,
        "VFIO domains must disable the legacy PS/2 controller",
    )
    guest_xml_contract = (
        ROOT / "tools/guest_xml_contract.py"
    ).read_text()
    check(
        '"ps2": attr(root, "./features/ps2", "state")'
        in guest_xml_contract,
        "guest XML comparison must pin the PS/2 feature state",
    )

    requires = bricks.get("brick_requires", {})
    role_names = {d.name for d in (ROOT / "roles").iterdir() if d.is_dir()}
    check(set(requires) <= role_names, "brick_requires names a role that does not exist")
    check(set(requires) == role_names - {"brick_guard"}, "every brick must appear in the graph")
    for brick, prerequisites in requires.items():
        check(set(prerequisites) <= set(requires), f"{brick} requires an unknown brick")
        check(brick not in prerequisites, f"{brick} requires itself")
    check(set(bricks.get("brick_playbooks", {})) == set(requires), "every brick must name its mounting playbook")
    check(requires.get("looking_glass") == ["host_desktop_sway", "kvm_host"], "Looking Glass needs desktop and kvm_host")

    guard_tasks = (ROOT / "roles/brick_guard/tasks/main.yml").read_text()
    stamp_tasks = (ROOT / "roles/brick_guard/tasks/stamp.yml").read_text()
    check("brick_guard_brick in brick_requires" in guard_tasks, "brick_guard must reject an unknown brick name")
    check("brick_guard_brick in brick_playbooks" in guard_tasks, "brick_guard must reject a brick without a playbook mapping")
    check("default([])" not in guard_tasks, "brick_guard must not turn an unknown brick into an empty prerequisite list")
    check(bricks.get("brick_guard_planned") == [], "planned brick state must begin empty")
    check("brick_guard_planned" in stamp_tasks, "brick stamps must publish same-play state")
    check(
        "difference(brick_guard_planned)" in guard_tasks,
        "brick guards must accept prerequisites predicted earlier in the play",
    )

    resolved: set[str] = set()
    for _ in range(len(requires) + 1):
        resolved |= {brick for brick, prereqs in requires.items() if set(prereqs) <= resolved}
    check(resolved == set(requires), "the brick graph has a cycle")

    readme = (ROOT / "README.md").read_text()
    brick_catalog = (ROOT / "docs/brick-catalog.md").read_text()
    playbook_map = (ROOT / "docs/playbooks.md").read_text()
    check("docs/brick-catalog.md" in readme and "docs/playbooks.md" in readme,
          "README must route details to the grouped operator documentation")
    check("group_vars/all/bricks.yml" in readme and "stamp" in brick_catalog.lower(),
          "extension documentation must retain graph and stamp ownership")
    check("foundation.yml" in playbook_map and "lab.yml" in playbook_map
          and "v1-host.yml" in playbook_map,
          "playbook documentation must explain the three broad targets")

    check(requires.get("bootstrap_storage") == ["kvm_host"],
          "bootstrap storage validation belongs to the brick that owns libvirt")
    check(requires.get("image_store") == ["kvm_host", "bootstrap_storage"],
          "the image store must require the verified stage-1 storage hand-off")
    store_play = yaml.safe_load((root / "playbooks/image-store.yml").read_text())[0]
    store_roles = [entry.get("role") if isinstance(entry, dict) else entry for entry in store_play["roles"]]
    check(store_roles == ["brick_guard", "bootstrap_storage", "brick_guard", "image_store"],
          "image-store.yml must validate bootstrap storage before the image-store brick")

    verify_text = (root / "verify.sh").read_text()
    password_file_position = verify_text.find('PRIVATESTACK_BECOME_PASSWORD_FILE')
    tty_fallback_position = verify_text.find('elif [ -t 0 ]')
    check(
        password_file_position != -1
        and tty_fallback_position != -1
        and password_file_position < tty_fallback_position,
        "verify.sh must honor an explicit become password file before TTY fallback",
    )
    check(
        '--become-password-file "${PRIVATESTACK_BECOME_PASSWORD_FILE}"' in verify_text,
        "verify.sh must pass the configured become password file to render tests",
    )
    check(
        'mktemp "${runtime_dir}/privatestack-verify-become.XXXXXX"' in verify_text
        and "IFS= read -r -s become_password" in verify_text
        and "sudo -S -k -p '' -v" in verify_text
        and 'become_args=(--become-password-file "${render_password_file}")' in verify_text
        and "trap cleanup_render_password_file EXIT" in verify_text
        and "become_args=(-K)" not in verify_text
        and "if sudo -v; then" not in verify_text,
        "interactive verify must validate and hand off a private temporary become password file",
    )
    ci_text = (root / ".github/workflows/ci.yml").read_text()
    ci = load_mapping(root / ".github/workflows/ci.yml", errors)
    ci_run_blocks = "\n".join(
        step["run"]
        for job in ci["jobs"].values()
        for step in job["steps"]
        if isinstance(step.get("run"), str)
    )
    review_text = (root / "docs/independent-review-package.md").read_text()
    for text, where in (
        (verify_text, "verify.sh"),
        (ci_run_blocks, ".github/workflows/ci.yml"),
        (review_text, "docs/independent-review-package.md"),
    ):
        check(
            "hardware_profiles" not in text,
            f"{where} must not pass obsolete hardware_profiles render input",
        )
    for text, where in ((verify_text, "verify.sh"), (ci_text, "CI")):
        check("tests/*_contract.py" in text, f"{where} must discover structural contracts")
        check("tests/*-refusals.yml" in text, f"{where} must discover refusal suites")

    return errors


def main() -> int:
    errors = collect_errors()
    if errors:
        print("STATIC CONTRACT FAILED", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("static contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
