#!/usr/bin/env python3
"""Contract for shared read-only HyperLab host telemetry."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import tempfile
from types import ModuleType
from unittest.mock import Mock, call, patch

from jinja2 import Environment
import yaml


ROOT = Path(__file__).resolve().parents[1]
QML = "roles/host_desktop_common/files/quickshell/hyperlab/"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(
            "HyperLab Quickshell telemetry contract: "
            + message
        )


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def load_helper(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("privatestack_telemetry", path)
    require(spec is not None and spec.loader is not None, "telemetry bridge cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# What the kernel file may hold, and the name the bridge must report.
HOST_NAMES: list[tuple[bytes | None, str | None]] = [
    (b"hypervisor-01\n", "hypervisor-01"),
    (b"hypervisor-01", "hypervisor-01"),
    (b"lab.example.test\n", "lab.example.test"),
    (b"a" * 63 + b"\n", "a" * 63),
    (None, None),
    (b"", None),
    (b"\n", None),
    (b"(none)\n", None),
    (b"bad name\n", None),
    (b" hypervisor-01\n", None),
    (b"hypervisor-01 \n", None),
    (b"hypervisor-01\n\n", None),
    (b"-hypervisor\n", None),
    (b"hypervisor-\n", None),
    (b"lab..test\n", None),
    (b"a" * 64 + b"\n", None),
    (b".".join([b"a" * 63] * 4) + b"\n", None),
    (b"hyper\xffvisor\n", None),
    (b"hyper\x1bvisor\n", None),
]


def host_contract(helper: ModuleType) -> None:
    """The kernel's host name is reported only when it is one."""
    require(Path("/proc/sys/kernel/hostname") == helper.HOSTNAME,
            "host name must come from the kernel")
    with tempfile.TemporaryDirectory(prefix="hyperlab-hostname-") as tmp:
        for index, (raw, expected) in enumerate(HOST_NAMES):
            source = Path(tmp) / f"hostname-{index}"
            if raw is not None:
                source.write_bytes(raw)
            with patch.object(helper, "HOSTNAME", source):
                reading = helper.host_payload()
            require(reading.get("name") == expected,
                    f"host payload for {raw!r} named {reading.get('name')!r}, not {expected!r}")
            if expected is None:
                require(reading["class"] == "unavailable" and "unknown" not in reading["text"],
                        f"unreadable host name {raw!r} must be unavailable without guessing")
            else:
                require(reading["text"] == expected and reading["class"] == "",
                        f"host name {expected!r} must be its own display text")
        # A directory where the file should be is unreadable, not a name.
        with patch.object(helper, "HOSTNAME", Path(tmp)):
            require(helper.host_payload().get("name") is None,
                    "an unreadable host name source produced a name")
        with patch.object(helper, "HOSTNAME", Path(tmp) / "hostname-0"), \
                patch.object(helper, "audio_payload", lambda: {}), \
                patch.dict(os.environ, {"CUSTOSPHERA_GUARDIAN_MOTION": "off"}):
            reading = helper.snapshot()
        require(list(reading) == ["temperature", "network", "audio", "battery", "host"]
                and reading["host"].get("name") == "hypervisor-01",
                "snapshot must carry the host name after the other fields")


CONDITIONAL_FIELDS = {"guardian_gpu": {"type": "boolean", "motion": ["subtle", "full"]}}


def check_snapshots(helper: ModuleType, stage: dict) -> None:
    """The renderer observation is there only for the motions that need it."""
    base = stage["telemetry_fields"]
    sources = {f"{name}_payload": dict for name in base}
    parent = Path("/proc") / str(os.getppid())
    for mode in (None, "", "off", "Subtle", "invalid", "subtle", "full"):
        enabled = mode in ("subtle", "full")
        env = {} if mode is None else {"CUSTOSPHERA_GUARDIAN_MOTION": mode}
        for verified in (False, True):
            probe = Mock(return_value=verified)
            with patch.dict(os.environ, env, clear=True), \
                    patch.multiple(helper, integrated_only=probe, **sources):
                report = helper.snapshot()
            require(list(report) == base + ["guardian_gpu"] * enabled,
                    f"unexpected {mode} telemetry schema: {list(report)}")
            require(probe.call_args_list == [call(parent)] * enabled,
                    f"motion {mode} must probe {[str(parent)] * enabled}, not {probe.call_args_list}")
            require(not enabled or report["guardian_gpu"] is verified,
                    f"{mode} renderer observation must be the bridge boolean")
            require(all(report[field] == {} for field in base), "a base telemetry payload changed")


def check_declaration(stage: dict, tasks: list[dict]) -> None:
    """group_vars declares the conditional field and the role refuses any other."""
    require(stage.get("telemetry_conditional_fields") == CONDITIONAL_FIELDS,
            "conditional telemetry declaration differs from the renderer observation")
    name = "host_desktop_common_shell_stage.telemetry_conditional_fields"
    conditions = [condition for task in tasks
                  for condition in task.get("ansible.builtin.assert", {}).get("that", [])
                  if name in str(condition)]
    require(len(conditions) == 1, f"the role asserts {name} {len(conditions)} times, not once")
    accepts = Environment(autoescape=False).compile_expression(conditions[0])
    for declared, expected in (
        (CONDITIONAL_FIELDS, True),
        ({}, False),
        ({"guardian_gpu": {"type": "boolean", "motion": ["subtle"]}}, False),
        ({"guardian_gpu": {"type": "string", "motion": ["subtle", "full"]}}, False),
        ({**CONDITIONAL_FIELDS, "other": {}}, False),
    ):
        verdict = accepts(host_desktop_common_shell_stage={"telemetry_conditional_fields": declared})
        require(verdict is expected, f"the role's assert answers {verdict} for {declared}")


def main() -> int:
    shared = yaml.safe_load(
        text("group_vars/all/host-desktop.yml")
    )
    stage = shared["host_desktop_common_shell_stage"]

    require(
        stage["telemetry_enabled"] is True,
        "telemetry gate is not enabled",
    )
    require(
        stage["telemetry_bridge"]
        == "/usr/local/bin/privatestack-telemetry",
        "telemetry bridge changed",
    )
    require(
        stage["telemetry_poll_seconds"] == 30,
        "telemetry cadence changed",
    )
    require(
        stage["telemetry_fields"]
        == [
            "temperature",
            "network",
            "audio",
            "battery",
            "host",
        ],
        "telemetry field contract changed",
    )

    state = text(QML + "ShellState.qml")
    bar = text(QML + "HyperLabBar.qml")
    panel = text(QML + "SystemPanel.qml")
    osd = text(QML + "OsdSurface.qml")
    system = text(QML + "SystemCluster.qml")

    shared_qml = "\n".join(
        text(QML + name)
        for name in stage["surface_files"]
    )

    helper_path = (
        ROOT
        / "roles/host_desktop_common/files/"
        "privatestack-telemetry.py"
    )
    helper = helper_path.read_text(encoding="utf-8")
    bridge = load_helper(helper_path)
    check_snapshots(bridge, stage)
    host_contract(bridge)
    tasks = text("roles/host_desktop_common/tasks/main.yml")
    check_declaration(stage, yaml.safe_load(tasks))

    for marker in (
        '"/usr/local/bin/privatestack-telemetry"',
        "telemetryProcess",
        '"snapshot"',
        "temperaturePayload",
        "networkPayload",
        "audioPayload",
        "batteryPayload",
        "interval: 30000",
    ):
        require(
            marker in state,
            f"shared telemetry runtime marker missing: {marker}",
        )

    for marker in (
        "audioPayload: bar.shellState.audioPayload",
        "batteryPayload: bar.shellState.batteryPayload",
        "networkPayload: bar.shellState.networkPayload",
    ):
        require(
            marker in bar,
            f"rail telemetry wiring missing: {marker}",
        )

    for marker in (
        "cluster.audioPayload",
        "cluster.batteryPayload",
        "cluster.networkPayload",
        "cluster.attentionClass",
    ):
        require(
            marker in system,
            f"system telemetry marker missing: {marker}",
        )

    for marker in (
        "panel.shellState.networkPayload",
        "panel.shellState.audioPayload",
        "panel.shellState.batteryPayload",
        "panel.shellState.temperaturePayload",
    ):
        require(
            marker in panel,
            f"system panel telemetry marker missing: {marker}",
        )

    require(
        "osd.shellState.audioLevel" in osd
        and "function show(" not in osd
        and "IpcHandler" not in osd,
        "OSD accepts caller values",
    )

    # Audio is a number from the host, not a percentage parsed back out of
    # display text, so a localized or changed label cannot alter behaviour.
    for marker in (
        "audioLevel",
        '"percent"',
        '"muted"',
        '"maximum"',
        '"present"',
        "batteryPresence",
    ):
        require(
            marker in state,
            f"structured telemetry marker missing: {marker}",
        )

    for forbidden in (
        'indexOf("mute")',
        "match(/(",
        'text === "0%"',
        'indexOf("wifi")',
        'text === "offline"',
    ):
        require(
            forbidden not in shared_qml,
            f"telemetry display text became a state machine input: {forbidden}",
        )

    for marker in (
        "percent=percent",
        "muted=True",
        "muted=False",
        "present=False",
        "present=True",
        "AUDIO_MAXIMUM",
        'kind="offline"',
        "kind=link",
    ):
        require(
            marker in helper,
            f"structured telemetry bridge marker missing: {marker}",
        )

    for forbidden in (
        "/sys/",
        "/proc/",
        "wpctl",
        "nmcli",
        "upower",
        "sensors",
        "sudo",
        "pkexec",
        "hyprctl",
        "swaymsg",
        "virsh",
        "shell=True",
    ):
        require(
            forbidden not in shared_qml,
            f"QML crossed telemetry boundary: {forbidden}",
        )

    for marker in (
        "/sys/class/thermal",
        "/sys/class/hwmon",
        "/proc/net/route",
        "/sys/class/net",
        "/sys/class/power_supply",
        "/usr/bin/wpctl",
        "subprocess.run",
        '"snapshot"',
    ):
        require(
            marker in helper,
            f"bridge source marker missing: {marker}",
        )

    for forbidden in (
        "sudo",
        "pkexec",
        "hyprctl",
        "swaymsg",
        "virsh",
        "shell=True",
        "subprocess.Popen",
        "os.system",
        "write_text(",
    ):
        require(
            forbidden not in helper,
            f"telemetry bridge gained forbidden behavior: {forbidden}",
        )

    require(
        bool(helper_path.stat().st_mode & 0o111),
        "telemetry source is not executable",
    )

    for marker in (
        "Install the shared read-only host telemetry bridge",
        "src: privatestack-telemetry.py",
        "dest: /usr/local/bin/privatestack-telemetry",
        'mode: "0755"',
    ):
        require(
            marker in tasks,
            f"telemetry deployment marker missing: {marker}",
        )

    print("HyperLab shared host telemetry contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
