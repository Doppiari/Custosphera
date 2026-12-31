#!/usr/bin/env python3
"""Protect guest refusal, store, VFIO, network and lock ordering."""
from collections.abc import Iterator
from pathlib import Path
import re
from typing import Any

import yaml
from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from guest_contract import load_unique

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "roles/guest/tasks"


TOOL = ["{{ guest_python_bin }}", "{{ guest_lock_tool }}"]


def render(expression: str, **variables: Any) -> Any:
    return NativeEnvironment(undefined=StrictUndefined).from_string(expression).render(**variables)


def check_inspection() -> None:
    """Inspection can observe a cut before identity creation and stops before any write."""
    main = load_unique((TASKS / "main.yml").read_text())
    defaults = load_unique((ROOT / "roles/guest/defaults/main.yml").read_text())
    at, = [i for i, task in enumerate(main) if task.get("ansible.builtin.include_tasks") == "inspect.yml"]
    include, report, network = main[at:at + 3]
    assert set(include) == {"name", "ansible.builtin.include_tasks"}, include
    assert report.get("when") == "guest_operation == 'inspect'", "inspect must stop immediately after inspect.yml"
    assert set(report) == {"name", "when", "block"}, report
    assert network["name"] == "Refuse a missing or inactive selected network before VM operations", network
    end = report["block"][-1]
    assert set(end) == {"name", "ansible.builtin.meta"} and end["ansible.builtin.meta"] == "end_host", (
        "inspect can fall through to the lifecycle locks")
    identity, = [task for task in main[:at] if task["name"] == "Refuse a per-machine Machine without its identity"]
    assert identity["when"] == [
        "hyperlab_qemu_identity_mode == 'per-machine'", "guest_operation not in ['create', 'inspect']"
    ], identity

    play, = load_unique((ROOT / "playbooks/vm-inspect.yml").read_text())
    destroy, = load_unique((ROOT / "playbooks/vm-destroy.yml").read_text())
    assert play["become"] is True and play["gather_facts"] is False
    assert play["roles"] == destroy["roles"] == [
        {"role": "brick_guard", "vars": {"brick_guard_brick": "guest"}}, "guest"]
    assert play["vars"] == {"guest_operation": "inspect"}
    assert play["module_defaults"] == {"ansible.builtin.stat": {
        "get_checksum": False, "get_mime": False, "get_attributes": False}}
    assert set(play) == {*destroy, "gather_facts", "module_defaults"}, play
    assert play["hosts"] == destroy["hosts"]
    # Imports by the privileged schema validator must leave the checkout alone.
    assert destroy["environment"] == {"LC_ALL": "C"}
    assert play["environment"] == {**destroy["environment"], "PYTHONDONTWRITEBYTECODE": "1"}, (
        "inspect can write bytecode into the checkout")

    inspect = load_unique((TASKS / "inspect.yml").read_text())
    guard = load_unique((ROOT / "roles/brick_guard/tasks/main.yml").read_text())
    actions = {"ansible.builtin." + action for action in
               ("stat", "slurp", "getent", "set_fact", "assert", "debug", "command")}
    keywords = {"name", "when", "register", "changed_when", "failed_when", "check_mode",
                "loop", "loop_control", "vars"}
    calls = []
    for task in [*guard, *main[:at], *inspect, *report["block"][:-1]]:
        modules = set(task) - keywords
        assert len(modules) == 1 and modules <= actions, f"inspect reaches an unreviewed task: {task}"
        if "ansible.builtin.stat" in task:
            assert set(task["ansible.builtin.stat"]) == {"path"}, f"inspect overrides stat defaults: {task}"
        if "ansible.builtin.slurp" in task:
            # slurp reads a whole file into memory: the manifest, never a disk.
            assert task["ansible.builtin.slurp"] == {"src": "{{ hyperlab_root }}/state/layout.yml"}, (
                f"inspect reads a file other than the layout manifest: {task}")
        if "ansible.builtin.debug" in task:
            assert set(task["ansible.builtin.debug"]) == {"msg"}, f"inspect can hide its report: {task}"
        if "ansible.builtin.command" in task:
            assert task.get("changed_when") is False, f"inspect command can report a write: {task}"
            assert set(task["ansible.builtin.command"]) == {"argv"}, task
            argv = task["ansible.builtin.command"]["argv"]
            if isinstance(argv, str):
                argv = render(
                    argv, guest_python_bin="{{ guest_python_bin }}", guest_plan_tool="{{ guest_plan_tool }}",
                    guest_repository_root="repo", guest_spec="spec", hyperlab_root="store",
                    guest_resource_profiles_file="profiles", guest_resource_profile="")
            calls.append(argv)
    # changed_when cannot make a command read-only. Check its target too.
    python, virsh, name = "{{ guest_python_bin }}", "{{ guest_virsh_bin }}", "{{ guest_plan.name }}"
    assert len(calls) == 7, calls
    roots = calls[2][-1]
    assert calls == [
        [python, "{{ guest_schema_validator }}", "--root", "{{ guest_repository_root }}", "--spec", "{{ guest_spec }}"],
        [python, "{{ guest_plan_tool }}", "--root", "repo", "--spec", "spec", "--store", "store",
         "--resource-profiles", "profiles"],
        [python, "{{ guest_store_guard_tool }}", "--layout", "{{ hyperlab_root }}/state/layout.yml",
         "--store", "{{ hyperlab_root }}", "--require-management-roots", roots],
        [virsh, "dominfo", name],
        [virsh, "domstate", name],
        [virsh, "net-info", "{{ guest_plan.network_profile }}"],
        [virsh, "list", "--all", "--name"],
    ], calls
    # Only create and inspect can run before the first management directories exist.
    for operation in defaults["guest_supported_operations"]:
        required = render(roots, guest_operation=operation)
        assert required == ("false" if operation in ("create", "inspect") else "true"), (operation, required)


def commands(tasks: list[dict[str, Any]]) -> Iterator[tuple[str, list[str]]]:
    """Every (task name, argv) of a task file, nested blocks included, in order."""
    for task in tasks:
        argv = task.get("ansible.builtin.command", {}).get("argv")
        if isinstance(argv, list):
            yield task["name"], [str(item) for item in argv]
        for section in ("block", "rescue", "always"):
            yield from commands(task.get(section, []))


def check_locks() -> None:
    """Each lock of the plan is taken once, by the lock tool, and given back by rmdir."""
    taken, released = [], []
    for path in sorted(TASKS.glob("*.yml")):
        for name, argv in commands(yaml.safe_load(path.read_text(encoding="utf-8")) or []):
            if argv[:3] == [*TOOL, "acquire"]:
                assert argv[3] == "--lock" and len(argv) == 5, f"{path.name}: {name}: {argv}"
                taken.append(argv[4])
            elif argv[0] == "{{ guest_rmdir_bin }}":
                released.append(argv[1])
            # The owner's publication lock has another account and its own contract.
            elif argv[0] == "{{ guest_mkdir_bin }}":
                assert argv[1:] == ["{{ guest_identity_lock_path }}"], f"{path.name}: {name} takes a lock by hand"
    # Only the operation that took a lock gives it back.
    for filename, name, register in (
        ("start.yml", "Release the global start-capacity lock", "guest_capacity_lock_acquire"),
        ("start.yml", "Release the global GPU start lock", "guest_gpu_lock_acquire"),
        ("main.yml", "Release the global guest registry lock owned by this operation", "guest_registry_lock_acquire"),
        ("main.yml", "Release the per-VM operation lock", "guest_operation_lock_acquire"),
    ):
        tasks = yaml.safe_load((TASKS / filename).read_text(encoding="utf-8"))
        release = [task for outer in tasks for task in outer.get("always", []) if task["name"] == name]
        assert len(release) == 1, f"{filename}: {name} is not in an always section"
        assert f"{register}.rc == 0" in release[0]["when"], f"{filename}: {name} runs for a lock it did not take"
    # Neither validation nor a dry run takes the Machine's own lock: the check
    # that writes nothing is what refuses them, so it runs for every operation
    # that reaches the lock, before the acquisition.
    main = yaml.safe_load((TASKS / "main.yml").read_text(encoding="utf-8"))
    names = [task["name"] for task in main]
    assert names.count("Check whether the operation lock already exists") == 1, "main.yml: no check of the lock"
    at = names.index("Check whether the operation lock already exists")
    check, refuse, acquire = main[at:at + 3]
    assert check["ansible.builtin.command"]["argv"] == [*TOOL, "check", "--lock", "{{ guest_plan.lock_path }}"], check
    assert "when" not in check and check.get("check_mode") is False and check["changed_when"] is False, (
        f"the check of the lock skips an operation or a dry run: {check}")
    assert "when" not in refuse and refuse.get("ansible.builtin.assert", {}).get("that") == [
        f"{check['register']}.rc == 0"], f"the check of the lock is not enforced at once: {refuse}"
    assert acquire["name"] == "Acquire the per-VM operation lock", "the lock is taken before it is checked"
    plan_locks = [f"{{{{ guest_plan.{key} }}}}" for key in
                  ("lock_path", "registry_lock_path", "gpu_lock_path", "capacity_lock_path")]
    assert taken == plan_locks, taken
    assert sorted(released) == sorted([*plan_locks, "{{ guest_identity_lock_path }}"]), released


def check_gpu_choice() -> None:
    """A start defines the shape it was asked for under both locks, before anything is checked against it."""
    tasks = yaml.safe_load((TASKS / "start.yml").read_text(encoding="utf-8"))
    names = [task["name"] for task in tasks]
    gate = names.index("Gate and start the shut-off domain atomically against other starts")
    # What a choice alone can be refused for is refused before a store is
    # looked at, and what needs the running Machine before its lock is.
    main = [task["name"] for task in yaml.safe_load((TASKS / "main.yml").read_text(encoding="utf-8"))]
    preflight = [
        "Publish the deterministic guest plan",
        "Refuse a GPU choice this operation cannot honour",
        "Verify managed store paths before inspecting guest-owned artefacts",
        "Load existing managed state when present",
        "Rebuild the live VFIO contract for hardware-sensitive operations",
        "Validate a running Machine that is asked for a GPU shape",
        "Refuse to change the GPU of a running Machine",
        "Check whether the operation lock already exists",
        "Acquire the per-VM operation lock",
    ]
    assert [name for name in main if name in preflight] == preflight, f"main.yml: a GPU choice is judged late: {main}"
    block = tasks[gate]["block"]
    order = [task["name"] for task in block]
    wanted = [
        "Acquire the global GPU start lock",
        "Acquire the global start-capacity lock",
        "Read the domain power state again under the locks",
        "Refuse a domain that is no longer shut off",
        "Refuse a GPU that a domain outside HyperLab already defines",
        "Choose the GPU shape this start defines",
        "Define the chosen GPU shape",
        "Recheck exclusive PCI and SPICE ownership under the GPU lock",
        "Recheck live memory while holding the capacity lock",
        "Reduce an automatic allocation that no longer fits",
        "Start QEMU and verify that it stayed up",
    ]
    assert [name for name in order if name in wanted] == wanted, (
        f"start.yml: the chosen GPU shape is defined out of order: {order}")
    define = block[order.index("Define the chosen GPU shape")]
    assert define["ansible.builtin.include_tasks"] == "reconfigure.yml", define
    assert define["vars"] == {"guest_reconfigure_gpu_shape_only": True}, define
    # The transaction has two doors in a start and no third one anywhere in it.
    included = [name for task in tasks for name in includes(task, "reconfigure.yml")]
    assert included == ["Define the chosen GPU shape", "Reduce an automatic allocation that no longer fits"], included


def includes(task: dict[str, Any], filename: str) -> Iterator[str]:
    """The names of the tasks that include a file, nested blocks included, in order."""
    if task.get("ansible.builtin.include_tasks") == filename:
        yield task["name"]
    for section in ("block", "rescue", "always"):
        for inner in task.get(section, []):
            yield from includes(inner, filename)


def main() -> int:
    check_inspection()
    check_locks()
    check_gpu_choice()
    main_text = (TASKS / "main.yml").read_text(encoding="utf-8")

    plan = main_text.index("- name: Build the deterministic guest plan without side effects")
    publish = main_text.index("- name: Publish the deterministic guest plan")
    store_guard = main_text.index(
        "- name: Verify managed store paths before inspecting guest-owned artefacts"
    )
    inspect = main_text.index("- name: Inspect existing guest-owned state")
    network = main_text.index(
        "- name: Refuse a missing or inactive selected network before VM operations"
    )
    transaction_preflight = main_text.index(
        "- name: Refuse create or reset on an unsafe transaction shape before host writes"
    )
    reset_preflight = main_text.index(
        "- name: Refuse an unsafe reset request before host writes"
    )
    creation_input_preflight = main_text.index(
        "- name: Require safe creation inputs before create or reset host writes"
    )
    vfio = main_text.index(
        "- name: Rebuild the live VFIO contract for hardware-sensitive operations"
    )
    verify_base = main_text.index(
        "- name: Verify the sealed base before any operation that depends on it"
    )
    packages = main_text.index(
        "- name: Install lifecycle dependencies after every read-only gate"
    )
    roots = main_text.index(
        "- name: Create guest management roots before acquiring the first VM lock"
    )
    post_roots = main_text.index("- name: Verify the reconciled guest management roots")
    per_vm = main_text.index("- name: Acquire the per-VM operation lock")
    registry = main_text.index("- name: Acquire the global guest registry lock")
    libvirt_registry = main_text.index(
        "- name: Check UUID, MAC and host-device ownership across libvirt"
    )
    dispatch_create = main_text.index("- name: Dispatch guest creation")
    dispatch_resize = main_text.index("- name: Dispatch managed disk expansion")
    dispatch_reconfigure = main_text.index(
        "- name: Dispatch managed offline resource reconfiguration"
    )
    dispatch_destroy = main_text.index("- name: Dispatch guest destruction")
    release_registry = main_text.index(
        "- name: Release the global guest registry lock owned by this operation"
    )
    release_per_vm = main_text.index("- name: Release the per-VM operation lock")

    assert plan < publish < store_guard < inspect < network < transaction_preflight
    assert (
        transaction_preflight
        < reset_preflight
        < creation_input_preflight
        < vfio
        < verify_base
    )
    assert verify_base < packages < roots < post_roots < per_vm
    assert per_vm < registry < libvirt_registry < dispatch_create
    assert dispatch_create < dispatch_resize < dispatch_reconfigure < dispatch_destroy
    assert dispatch_destroy < release_registry < release_per_vm

    assert "ansible.builtin.package:" not in main_text[:verify_base]
    verify_block = main_text[verify_base:packages]
    assert "guest_operation == 'create' and guest_transaction_clean" in verify_block
    assert "guest_plan.lifecycle == 'disposable'" in verify_block
    assert (
        "guest_operation in ['create', 'reset', 'start', 'power-cycle', 'validate', 'resize', 'reconfigure']"
        in verify_block
    )
    assert "guest_confirm_reset == guest_plan.name" in main_text[reset_preflight:vfio]
    assert "guest_cloud_init_ssh_public_keys" in main_text[creation_input_preflight:vfio]
    assert "guest_network_defined" in main_text[network:transaction_preflight]
    assert "guest_network_active" in main_text[network:transaction_preflight]
    assert "vfio.yml" in main_text[vfio:verify_base]
    assert "guest_registry_lock_acquire.rc == 0" in main_text[registry:release_per_vm]
    assert "libvirt-registry.yml" in main_text[registry:dispatch_create]
    assert "guest_store_guard_tool" in main_text[store_guard:inspect]
    assert "--require-management-roots" in main_text[store_guard:inspect]

    inspect_text = (TASKS / "inspect.yml").read_text(encoding="utf-8")
    required = inspect_text.index("guest_required_artifact_flags")
    transient = inspect_text.index("guest_transient_artifact_flags")
    unexpected = inspect_text.index("guest_unexpected_artifact_flags")
    classify = inspect_text.index("- name: Classify the managed guest transaction")
    required_block = inspect_text[required:transient]
    unexpected_block = inspect_text[unexpected:classify]
    assert "guest_nvram_stat.stat.exists" not in required_block
    assert "guest_nvram_stat.stat.exists" in unexpected_block
    assert "if not guest_plan.requires_uefi else []" in unexpected_block
    assert "and not guest_nvram_stat.stat.exists" in inspect_text[classify:]

    libvirt_text = (TASKS / "libvirt-registry.yml").read_text(encoding="utf-8")
    assert "domname" in libvirt_text
    assert "domiflist" in libvirt_text
    assert "--persistent" in libvirt_text
    assert "guest_libvirt_active_domain_names" in libvirt_text
    assert "guest_libvirt_persistent_domain_names" in libvirt_text
    assert "guest_libvirt_live_interfaces" in libvirt_text
    assert "guest_libvirt_persistent_interfaces" in libvirt_text
    assert libvirt_text.count("item.item == guest_plan.name") == 2
    assert "vfio-registry.yml" in libvirt_text

    vfio_text = (TASKS / "vfio.yml").read_text(encoding="utf-8")
    assert vfio_text.index(
        "Build the host-local VFIO plan without side effects"
    ) < vfio_text.index("Inspect the kvmfr character device")
    assert vfio_text.index(
        "Inspect the kvmfr character device"
    ) < vfio_text.index(
        "Read the loaded kvmfr shared-memory size through its ioctl"
    )
    assert "guest_kvmfr_size_tool" in vfio_text
    assert "/sys/module/kvmfr/parameters/static_size_mb" not in vfio_text
    assert "vfio-pci" in vfio_text
    assert "iommu_group" in vfio_text

    start_text = (TASKS / "start.yml").read_text(encoding="utf-8")
    gpu_lock = start_text.index("- name: Acquire the global GPU start lock")
    capacity_lock = start_text.index("- name: Acquire the global start-capacity lock")
    registry_check = start_text.index(
        "- name: Recheck exclusive PCI and SPICE ownership under the GPU lock"
    )
    virsh_start = start_text.index("- name: Start the managed domain")
    release_capacity = start_text.index("- name: Release the global start-capacity lock")
    release_gpu = start_text.index("- name: Release the global GPU start lock")
    assert gpu_lock < capacity_lock < registry_check < virsh_start
    assert virsh_start < release_capacity < release_gpu

    create_text = (TASKS / "create.yml").read_text(encoding="utf-8")
    main_tasks = yaml.safe_load(main_text)
    create_tasks = yaml.safe_load(create_text)
    creation_input_task = next(
        task
        for task in main_tasks
        if task.get("name")
        == "Require safe creation inputs before create or reset host writes"
    )
    create_input_task = next(
        task
        for task in create_tasks
        if task.get("name")
        == "Require safe host-local SSH public keys for a Linux guest"
    )
    assert creation_input_task.get("when") == [
        "guest_operation in ['create', 'reset']",
        "guest_plan.cloud_init",
    ]
    assert (
        creation_input_task["ansible.builtin.assert"]
        == create_input_task["ansible.builtin.assert"]
    )
    freeze = create_text.index("- name: Freeze ownership of a new guest transaction")
    create = create_text.index("- name: Create a new standard guest transaction")
    define = create_text.index("- name: Define the persistent libvirt domain")
    refresh = create_text.index("- name: Refresh committed artifact observations")
    read_state = create_text.index("- name: Read the new managed state")
    verify = create_text.index(
        "- name: Verify the complete transaction before returning success"
    )
    rescue = create_text.index(
        "- name: Undefine a domain created by the failed transaction"
    )
    assert freeze < create < define < refresh < read_state < verify < rescue
    assert 'guest_create_new_transaction: "{{ guest_transaction_clean }}"' in create_text
    assert "when: guest_create_new_transaction" in create_text[create:define]
    assert "register: guest_domain_define" in create_text[define:rescue]
    assert "guest_domain_define is defined" in create_text[rescue:]
    assert "guest_domain_define.rc | default(1) == 0" in create_text[rescue:]

    validate_text = (TASKS / "validate.yml").read_text(encoding="utf-8")
    assert "Create the transient guest validation parent" not in validate_text
    assert 'path: "{{ guest_tmp_root }}"' in validate_text
    assert 'prefix: "privatestack-guest.{{ guest_plan.name }}."' in validate_text
    validate_tasks = yaml.safe_load(validate_text)
    disk_chain_read = next(
        task
        for task in validate_tasks
        if task.get("name")
        == "Inspect the managed qcow2 chain while the domain is shut off"
    )
    assert disk_chain_read.get("check_mode") is False
    assert disk_chain_read.get("changed_when") is False

    task_names = [task.get("name") for task in validate_tasks]
    memory_binding_name = "Bind the committed memory allocation to domain validation"
    render_name = "Verify the managed domain contract in a transient directory"
    assert memory_binding_name in task_names
    assert task_names.index(memory_binding_name) < task_names.index(render_name)
    memory_binding = validate_tasks[task_names.index(memory_binding_name)]
    assert memory_binding["ansible.builtin.set_fact"]["guest_resolved_memory_mb"] == (
        "{{ guest_existing_state.memory_mb | int }}"
    )

    xml_validation = validate_tasks[task_names.index(render_name)]["block"]
    xml_task_names = [task.get("name") for task in xml_validation]
    strict_xml = xml_task_names.index("Compare only the domain fields owned by the guest brick")
    legacy_xml = xml_task_names.index("Recognize only the pre-DAC-pin managed domain contract")
    legacy_sound_xml = xml_task_names.index(
        "Recognize only the pre-audio managed domain contract"
    )
    refuse_xml = xml_task_names.index(
        "Refuse domain drift or an unsafe managed XML migration context"
    )
    commit_xml = xml_task_names.index("Commit the migrated managed XML")
    redefine_xml = xml_task_names.index(
        "Redefine only the exact shut-off legacy managed domain"
    )
    verify_xml = xml_task_names.index("Verify the migrated domain against the strict contract")
    assert strict_xml < legacy_xml < legacy_sound_xml < refuse_xml
    assert refuse_xml < commit_xml < redefine_xml < verify_xml
    legacy_task = xml_validation[legacy_xml]
    assert "--allow-legacy-missing-dac-relabel" in legacy_task["ansible.builtin.command"]["argv"]
    legacy_sound_task = xml_validation[legacy_sound_xml]
    assert "--allow-legacy-missing-spice-sound" in (
        legacy_sound_task["ansible.builtin.command"]["argv"]
    )
    refusal = xml_validation[refuse_xml]["ansible.builtin.assert"]
    refusal_text = " ".join(str(item) for item in refusal["that"])
    assert "guest_operation == 'create'" in refusal_text
    assert "guest_operation in ['create', 'resize', 'reconfigure']" in refusal_text
    assert "guest_domain_state == 'shut off'" in refusal_text

    resize_text = (TASKS / "resize.yml").read_text(encoding="utf-8")
    pending_commit = resize_text.index(
        "- name: Commit the pending resize marker before touching qcow2"
    )
    qcow2_resize = resize_text.index(
        "- name: Expand the qcow2 only when it still has the committed old size"
    )
    expanded_verify = resize_text.index(
        "- name: Verify the expanded virtual size and lifecycle chain"
    )
    state_commit = resize_text.index(
        "- name: Atomically commit the new managed disk size"
    )
    final_validation = resize_text.index(
        "- name: Validate the complete resized transaction"
    )

    assert pending_commit < qcow2_resize < expanded_verify
    assert expanded_verify < state_commit < final_validation
    assert "guest_domain_state == 'shut off'" in resize_text
    assert "guest_confirm_resize == guest_plan.name" in resize_text
    assert "resize_pending" in resize_text
    assert "guest_resize_needs_qcow2_growth | bool" in resize_text
    assert "'backing-filename-format'" in resize_text

    reconfigure_text = (TASKS / "reconfigure.yml").read_text(encoding="utf-8")
    source_validation = reconfigure_text.index(
        "- name: Validate the committed source transaction before reconfiguration"
    )
    target_memory = reconfigure_text.index(
        "- name: Resolve the target memory against the live host budget"
    )
    target_define = reconfigure_text.index("- name: Define the target persistent domain")
    xml_commit = reconfigure_text.index("- name: Commit the target managed XML")
    state_commit = reconfigure_text.index("- name: Commit the target managed state")
    final_validation = reconfigure_text.index(
        "- name: Validate the complete reconfigured transaction"
    )
    rollback = reconfigure_text.index(
        "- name: Restore the captured libvirt definition after a failed commit"
    )
    assert source_validation < target_memory < target_define
    assert target_define < xml_commit < state_commit < final_validation < rollback
    assert "guest_domain_state == 'shut off'" in reconfigure_text
    assert "guest_confirm_reconfigure == guest_plan.name" in reconfigure_text
    assert "guest_existing_state.resize_pending" in reconfigure_text

    defaults = yaml.safe_load(
        (ROOT / "roles/guest/defaults/main.yml").read_text(encoding="utf-8")
    )
    assert "resize" in defaults["guest_supported_operations"]
    assert "reconfigure" in defaults["guest_supported_operations"]
    assert "inspect" in defaults["guest_supported_operations"]
    assert defaults["guest_inspect_expect"] == ""
    key_pattern = re.compile(defaults["guest_ssh_public_key_pattern"])
    assert key_pattern.fullmatch("ssh-ed25519 AAAA workstation")
    assert key_pattern.fullmatch("sk-ssh-ed25519@openssh.com AAAA token")
    assert key_pattern.fullmatch("sk-ecdsa-sha2-nistp256@openssh.com AAAA token")
    assert not key_pattern.fullmatch("-----BEGIN OPENSSH PRIVATE KEY-----")
    assert not key_pattern.fullmatch("ssh-ed25519 AAAA\nsecond-line")

    print("guest order contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
