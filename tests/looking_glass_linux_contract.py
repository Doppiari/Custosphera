#!/usr/bin/env python3
"""Contracts for the opt-in Linux Looking Glass sender experiment."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "tools/guest_plan.py"
VFIO_PLAN = ROOT / "tools/vfio_plan.py"
SPEC = ROOT / "vm-specs/arch-dev-vfio.yml"
PROFILES = ROOT / "group_vars/all/vm-resource-profiles.yml"
STORE = Path("/var/lib/privatestack/hyperlab")


def run(*argv: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        input=stdin,
        text=True,
        capture_output=True,
        check=False,
    )


def main() -> int:
    plan_result = run(
        sys.executable,
        str(PLAN),
        "--root",
        str(ROOT),
        "--spec",
        str(SPEC),
        "--store",
        str(STORE),
        "--resource-profiles",
        str(PROFILES),
    )
    assert plan_result.returncode == 0, plan_result.stderr
    plan = json.loads(plan_result.stdout)
    assert plan["name"] == "arch-dev-vfio"
    assert plan["os_family"] == "linux"
    assert plan["device_profile"] == "vfio"
    assert plan["looking_glass"] is True
    assert plan["looking_glass_mode"] == "linux-experimental"
    assert plan["looking_glass_host_build_required"] is None
    # The spec names no size: the computer it starts on decides (ADR 0007).
    assert plan["resource_profile"] is None
    assert plan["memory_request"] == "auto"
    assert plan["vcpus"] == 4

    hardware = yaml.safe_load((ROOT / "group_vars/all/hardware.yml").read_text())
    trust = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())[
        "gpu_trust_levels"
    ]
    looking = yaml.safe_load(
        (ROOT / "group_vars/all/looking-glass.yml").read_text()
    )
    with tempfile.TemporaryDirectory() as temporary:
        report = Path(temporary) / "hardware-profile.yml"
        report.write_text(
            yaml.safe_dump(
                {
                    "host_profile": "nitro-3060",
                    "vfio_ids": ["10de:2520", "10de:228e"],
                    "vfio_devices": [
                        {"id": "10de:2520", "pci": "01:00.0"},
                        {"id": "10de:228e", "pci": "01:00.1"},
                    ],
                    "gpu_pci": "01:00.0",
                    "gpu_audio_pci": "01:00.1",
                    "cpu_threads": 8,
                },
                sort_keys=False,
            )
        )
        vfio_result = run(
            sys.executable,
            str(VFIO_PLAN),
            "--report",
            str(report),
            "--profiles-file",
            str(ROOT / "group_vars/all/hardware.yml"),
            "--profiles-json",
            json.dumps(hardware["host_profiles"]),
            "--trust-levels-json",
            json.dumps(trust),
            "--looking-glass-build",
            str(looking["hyperlab_looking_glass_build"]),
            "--looking-glass-device",
            str(looking["hyperlab_looking_glass_device"]),
            "--looking-glass-shm-mb",
            "64",
            "--spice-host",
            str(looking["hyperlab_looking_glass_spice_host"]),
            "--spice-port",
            str(looking["hyperlab_looking_glass_spice_port"]),
            stdin=json.dumps(plan),
        )
        assert vfio_result.returncode == 0, vfio_result.stderr
        vfio = json.loads(vfio_result.stdout)
        assert vfio["looking_glass_enabled"] is True
        assert vfio["looking_glass_mode"] == "linux-experimental"
        assert vfio["looking_glass_shm_bytes"] == 64 * 1024 * 1024
        assert vfio["cpu_pinning"]["enabled"] is True

        env = Environment(
            loader=FileSystemLoader(str(ROOT / "roles/guest/templates")),
            undefined=StrictUndefined,
            autoescape=False,
            keep_trailing_newline=True,
        )
        rendered = env.get_template("domain.xml.j2").render(
            guest_plan=plan,
            guest_resolved_memory_mb=16384,
            guest_vfio=vfio,
            hyperlab_looking_glass_spice_socket_dir=looking[
                "hyperlab_looking_glass_spice_socket_dir"
            ],
        )
        assert "ivshmem-plain" in rendered
        assert "/dev/kvmfr0" in rendered
        assert 'listen type="socket"' in rendered
        assert "/run/hyperlab-spice/" in rendered
        assert "<vcpupin" in rendered

    defaults = yaml.safe_load(
        (ROOT / "roles/guest_looking_glass_linux/defaults/main.yml").read_text()
    )
    tasks = (ROOT / "roles/guest_looking_glass_linux/tasks/main.yml").read_text()
    patch_path = (
        ROOT
        / "roles/guest_looking_glass_linux/files/portal-compat-runtime.patch"
    )
    patch_sha256 = hashlib.sha256(patch_path.read_bytes()).hexdigest()
    runtime_patch_path = (
        ROOT
        / "roles/guest_looking_glass_linux/files/pipewire-thread-loop-runtime.patch"
    )
    runtime_patch_sha256 = hashlib.sha256(
        runtime_patch_path.read_bytes()
    ).hexdigest()
    # SPA formats are enum values, not flags. The sender must not mark 8-bit
    # SDR frames HDR/PQ, or colour-managed clients tag sRGB as ST2084.
    runtime_patch_text = runtime_patch_path.read_text()
    assert "+      info.format == SPA_VIDEO_FORMAT_xBGR_210LE ||" in runtime_patch_text
    assert "+      info.format == SPA_VIDEO_FORMAT_RGBA_F16;" in runtime_patch_text
    assert "+  this->hdrPQ  = this->hdr;" in runtime_patch_text
    assert "-  this->hdr    = info.format & (" in runtime_patch_text
    graph = yaml.safe_load((ROOT / "group_vars/all/bricks.yml").read_text())
    assert defaults["guest_looking_glass_linux_experimental"] is False
    assert defaults["guest_looking_glass_linux_commit"] == (
        "{{ hyperlab_looking_glass_commit }}"
    )
    assert defaults["guest_looking_glass_linux_packages"] == [
        "dkms",
        "{{ guest_looking_glass_linux_headers_package }}",
        "git",
        "cmake",
        "gcc",
        "make",
        "pkgconf",
        "glib2",
        "libpipewire",
    ]
    assert defaults["guest_looking_glass_linux_compat_patch"] == (
        "portal-compat-runtime.patch"
    )
    assert defaults["guest_looking_glass_linux_compat_patch_sha256"] == patch_sha256
    assert patch_sha256 == (
        "39b1c54d437fbb8729b19ded778477b57bd005da679fdce07b59c9a37e923ec2"
    )
    assert defaults["guest_looking_glass_linux_runtime_patch"] == (
        "pipewire-thread-loop-runtime.patch"
    )
    assert (
        defaults["guest_looking_glass_linux_runtime_patch_sha256"]
        == runtime_patch_sha256
    )
    assert runtime_patch_sha256 == (
        "bbbff8ca21426c0720e3bf7a6b8db00ab3a9f4a6723ff3bc7c66b4a449e23a01"
    )
    assert "guest_looking_glass_linux_compat_patch_sha256" in tasks
    assert "guest_looking_glass_linux_runtime_patch_sha256" in tasks
    assert "runtime_patch_sha256:" in tasks
    assert "compat_patch_sha256:" in tasks
    # The stamp names the binary the build installed, and a stamp without
    # that digest, or with another binary in place, rebuilds the sender.
    assert (
        "binary_sha256: {{ guest_looking_glass_linux_built_binary.stat.checksum"
        in tasks
    )
    assert (
        "guest_looking_glass_linux_stamp_data.binary_sha256 | default('') !=\n"
        "         guest_looking_glass_linux_existing_binary.stat.checksum"
        in tasks
    )
    assert tasks.count("checksum_algorithm: sha256") >= 4
    sender_playbook = (ROOT / "playbooks/guest-looking-glass-linux.yml").read_text()
    assert "Refuse a running kernel without its build tree" in sender_playbook
    assert "/usr/lib/modules/{{ ansible_facts['kernel'] }}/build" in sender_playbook
    assert "guest_looking_glass_linux" in sender_playbook
    for whole_profile_role in ("workstation_kernel", "guest_gpu_nvidia", "guest_desktop_hyprland"):
        assert whole_profile_role not in sender_playbook, whole_profile_role
    assert "--check" in tasks
    assert (
        "Build with the reviewed Linux sender patches\n"
        "      when: not ansible_check_mode\n"
        "      block:" in tasks
    )
    assert "checkout" in tasks
    assert "register: guest_looking_glass_linux_compat_patch_apply" in tasks
    assert "register: guest_looking_glass_linux_runtime_patch_apply" in tasks
    assert "guest_looking_glass_linux_compat_patch_apply is defined" in tasks
    assert "guest_looking_glass_linux_runtime_patch_apply is defined" in tasks
    assert "guest_looking_glass_linux_compat_patch_apply.rc" in tasks
    assert "guest_looking_glass_linux_runtime_patch_apply.rc" in tasks
    assert "| default(1) == 0" in tasks
    assert "-Wno-error" not in tasks
    assert defaults["guest_looking_glass_linux_kvmfr_version"] == "0.0.12"
    assert defaults["guest_looking_glass_linux_kvmfr_device"] == "/dev/kvmfr0"
    assert defaults["guest_looking_glass_linux_kvmfr_pci_id"] == "1af4:1110"
    assert defaults["guest_looking_glass_linux_capture_output"] == "HEADLESS-0"
    assert defaults["guest_looking_glass_linux_capture_max_fps"] == 144
    assert defaults["guest_looking_glass_linux_xdph_picker"] == (
        "/usr/local/bin/privatestack-looking-glass-xdph-picker"
    )
    assert defaults["guest_looking_glass_linux_xdph_config"] == (
        "/home/{{ admin_user }}/.config/hypr/xdph.conf"
    )
    assert "static_size_mb" in tasks
    assert "/etc/modules-load.d/kvmfr.conf" in tasks
    assert '- "{{ guest_looking_glass_linux_kvmfr_version }}"' in tasks
    assert '- "{{ ansible_facts[\'kernel\'] }}"' in tasks
    assert "': installed'" in tasks
    assert "70-kvmfr-guest.rules.j2" in tasks
    assert "Kernel driver in use: kvmfr" in tasks
    assert "--subsystem-match=kvmfr" in tasks
    sender_config = (
        ROOT
        / "roles/guest_looking_glass_linux/templates/looking-glass-host.ini.j2"
    ).read_text()
    assert "shmFile={{ guest_looking_glass_linux_kvmfr_device }}" in sender_config
    guest_rule = (
        ROOT
        / "roles/guest_looking_glass_linux/templates/70-kvmfr-guest.rules.j2"
    ).read_text()
    assert 'OWNER="{{ admin_user }}"' in guest_rule
    assert 'MODE="0600"' in guest_rule
    assert "\\n" not in guest_rule
    assert guest_rule.endswith("\n")
    assert "-DUSE_XCB=OFF" in tasks
    assert "-DUSE_PIPEWIRE=ON" in tasks
    assert "runtime_enabled: false" in tasks
    # The experimental sender is never a service. The only service the role
    # touches is udev, restarted when its rules predate the workstation account.
    assert tasks.count("systemd_service") == 1, "the sender must not become a service"
    assert "ansible.builtin.systemd_service:\n        name: systemd-udevd.service\n        state: restarted" in tasks
    restat = tasks.index("Re-read udev rules created before the workstation account existed")
    assert tasks.index("- name: Inspect the guest kvmfr device\n") < restat < tasks.index("Require the PCI-backed guest transport")
    assert "register: guest_looking_glass_linux_kvmfr_restat" in tasks, (
        "a skipped second inspection must not overwrite the first"
    )
    assert "xdph-headless-picker.sh.j2" in tasks
    assert "xdph.conf.j2" in tasks
    assert 'mode: "0755"' in tasks
    assert 'mode: "0600"' in tasks

    portal_env = Environment(
        loader=FileSystemLoader(
            str(ROOT / "roles/guest_looking_glass_linux/templates")
        ),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    portal_vars = {
        "guest_looking_glass_linux_capture_output": "HEADLESS-0",
        "guest_looking_glass_linux_capture_max_fps": 144,
        "guest_looking_glass_linux_xdph_picker": (
            "/usr/local/bin/privatestack-looking-glass-xdph-picker"
        ),
    }
    picker = portal_env.get_template("xdph-headless-picker.sh.j2").render(
        **portal_vars
    )
    assert "/usr/bin/hyprctl -j monitors" in picker
    assert "json.load(sys.stdin)" in picker
    assert "monitor.get(\"name\") == wanted" in picker
    assert "and not monitor.get(\"disabled\", False)" in picker
    assert "[SELECTION]/screen:%s\\n" in picker
    assert "guest_looking_glass_linux_capture_output='HEADLESS-0'" in picker
    portal_config = portal_env.get_template("xdph.conf.j2").render(
        **portal_vars
    )
    assert "max_fps = 144" in portal_config
    assert (
        "custom_picker_binary = "
        "/usr/local/bin/privatestack-looking-glass-xdph-picker"
        in portal_config
    )
    assert "brick_guard_brick: guest_looking_glass_linux" in tasks
    assert graph["brick_requires"]["guest_looking_glass_linux"] == [
        "guest_desktop_hyprland"
    ]

    print("Linux Looking Glass experiment contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
