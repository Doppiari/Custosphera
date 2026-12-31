#!/usr/bin/env python3
"""Contract for the non-active shared HyperLab Quickshell foundation."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(
            f"HyperLab shared shell contract: {message}"
        )


# What the Sfere page was made of; it left the product on 2026-12-30.
REMOVED_PAGE_FILES = (
    "SfereView.qml",
    "SealFloor.qml",
    "SealAmbient.qml",
    "SealSpoke.qml",
    "SealNetwork.qml",
    "SealPanel.qml",
    "HostKeystone.qml",
)


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def main() -> int:
    shared = yaml.safe_load(
        text("group_vars/all/host-desktop.yml")
    )

    product = shared["host_desktop_common_product_contract"]
    stage = shared["host_desktop_common_shell_stage"]

    require(
        product["supported_compositors"]
        == ["hyprland", "sway"],
        "shared shell lost one supported compositor",
    )
    require(
        product["shell"]["primary"] == "quickshell",
        "Quickshell is not the product shell target",
    )
    require(
        product["shell"]["scope"] == "shared",
        "shell became compositor-specific",
    )

    expected_stage = {
        "implementation": "quickshell",
        "config_name": "hyperlab",
        "config_root": "/etc/xdg/quickshell/hyperlab",
        "package": "quickshell",
        "reviewed_api_series": "0.3",
        "runtime_enabled": False,
        "replacement_enabled": False,
        "waybar_fallback_required": True,
        "gtk_surface_fallback_required": True,
        "compositor_specific_imports_allowed": False,
        "read_only_runtime_data_enabled": True,
        "read_only_status_bridge": "/usr/local/bin/privatestack-hyperlab",
        "trust_update_transport": "event-stream",
        "slow_poll_seconds": 30,
        "workspace_state_enabled": True,
        "workspace_state_bridge": "/usr/local/bin/privatestack-compositor-adapter",
        "workspace_update_transport": "event-stream",
        "surface_provenance_bridge": (
            "/usr/local/bin/privatestack-surface-provenance"
        ),
        "surface_provenance_transport": "correlated-stream",
        "focus_accent_enabled": True,
        "focus_accent_bridge": "/usr/local/bin/privatestack-focus-accent",
        "focus_accent_unit": "hyperlab-focus-accent.service",
        "keyboard_rgb_modes": ["off", "system-trust", "focus-trust"],
        "keyboard_rgb_default_mode": "off",
        "semantic_palette_enabled": True,
        "semantic_palette_user_path": ".config/hyperlab/palette-quickshell.json",
        "telemetry_enabled": True,
        "telemetry_bridge": "/usr/local/bin/privatestack-telemetry",
        "telemetry_poll_seconds": 30,
        "telemetry_fields": [
            "temperature",
            "network",
            "audio",
            "battery",
            "host",
        ],
        "session_controls_enabled": True,
        "session_action_bridge": "/usr/local/bin/privatestack-shell-actions",
        "session_state_transport": "file-watch",
        "session_actions": [
            "keyboard-cycle",
            "wallpaper-mode-toggle",
            "rgb-mode-toggle",
            "theme-cycle",
            "workspace-window-focus",
            "session-lock",
            "session-suspend",
            "session-logout",
            "session-reboot",
            "session-poweroff",
            "audio-mute-toggle",
            "audio-volume-up",
            "audio-volume-down",
        ],
        "design_system": "c9-platform",
        "surface_files": [
            "shell.qml",
            "Tokens.qml",
            "Theme.qml",
            "Icons.qml",
            "ShellState.qml",
            "ShellActions.qml",
            "MachineActions.qml",
            "ShellSurfaces.qml",
            "ShellIpc.qml",
            "ShellLabel.qml",
            "ShellIcon.qml",
            "ShellControl.qml",
            "ShellDivider.qml",
            "ShellCard.qml",
            "PanelRow.qml",
            "FocusFollow.qml",
            "SectionHeader.qml",
            "EmptyState.qml",
            "DashedFrame.qml",
            "IsolationGlyph.qml",
            "MachineSphere.qml",
            "NetworkSphere.qml",
            "SphereStill.qml",
            "ProvenanceMarker.qml",
            "ProvenanceTag.qml",
            "StateChip.qml",
            "HardwareSocket.qml",
            "PolicyCell.qml",
            "ResourceMeter.qml",
            "ActionFeedback.qml",
            "OperationTracker.qml",
            "ConfirmationSurface.qml",
            "HyperLabBar.qml",
            "IdentityMark.qml",
            "WorkspaceStrip.qml",
            "ContextCluster.qml",
            "ProvenanceBadge.qml",
            "GpuBadge.qml",
            "SystemCluster.qml",
            "ControlEntry.qml",
            "GuardianArtwork.qml",
            "HyperLabDesktop.qml",
            "WorkspaceSurface.qml",
            "InteractiveMapSurface.qml",
            "WorkspaceFrame.qml",
            "MachineStage.qml",
            "NetworkBand.qml",
            "MachineTile.qml",
            "MachineListRow.qml",
            "MachineContextPane.qml",
            "CreateMachineView.qml",
            "WorkbenchView.qml",
            "DevicesView.qml",
            "FullscreenFrame.qml",
            "ControlCenterView.qml",
            "DiagnosticsView.qml",
            "OwnershipInstrument.qml",
            "HostFooter.qml",
            "SystemPanel.qml",
            "OsdSurface.qml",
            "LauncherSurface.qml",
            "HostKeys.qml",
        ],
        "bridge_owner_files": [
            "ShellState.qml",
            "ShellActions.qml",
            "MachineActions.qml",
            "Theme.qml",
        ],
        "ipc_receiver_files": ["ShellIpc.qml"],
        "ipc_targets": [
            "launcher",
            "appearance",
            "osd",
            "panel",
            "workspace",
            "navigate",
            "bar",
            "networks",
            "session",
        ],
        "summoned_surfaces": [
            "launcher",
            "system-panel",
            "osd",
        ],
        "workspace_surface_kind": "floating-window",
        "workspace_destinations": [
            "machines",
            "controls",
            "diagnostics",
            "workbench",
            "devices",
        ],
        "desktop_surface_enabled": True,
        "desktop_surface_layer": "bottom",
        "desktop_surface_input": "none",
        "machine_action_bridge":
            "/usr/local/bin/privatestack-machine-actions",
        "machine_capability_source": "bridge",
        "machine_verbs": [
            "start",
            "shutdown",
            "reboot",
            "console",
            "ssh",
            "looking-glass",
            "force-stop",
        ],
        "machine_destructive_verbs": ["force-stop"],
        "parameterized_actions": ["workspace-select", "app-launch"],
        "product_navigation": {
            "hyprland": "quickshell",
            "sway": "recovery",
        },
    }

    for key, expected in expected_stage.items():
        require(
            key in stage and stage[key] == expected,
            f"shared shell stage invariant changed: {key}",
        )

    shell = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/shell.qml"
    )
    bar = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/HyperLabBar.qml"
    )
    tokens = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/Tokens.qml"
    )
    state = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/ShellState.qml"
    )
    # The declared list is the shell's whole surface for outside callers.
    receivers = re.findall(
        r'(?m)^    IpcHandler \{\n        target: "([a-z]+)"$',
        text(
            "roles/host_desktop_common/files/"
            "quickshell/hyperlab/ShellIpc.qml"
        ),
    )
    require(
        sorted(receivers) == sorted(stage["ipc_targets"]),
        f"declared IPC targets {stage['ipc_targets']} differ from the "
        f"receivers {receivers}",
    )
    identity = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/IdentityMark.qml"
    )
    trust = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/GpuBadge.qml"
    )
    context = text(
        "roles/host_desktop_common/files/"
        "quickshell/hyperlab/ContextCluster.qml"
    )
    tasks = text(
        "roles/host_desktop_common/tasks/main.yml"
    )

    for marker in (
        "//@ pragma ShellId hyperlab",
        "import Quickshell",
        "ShellRoot",
        "Variants",
        "model: Quickshell.screens",
        "HyperLabBar",
    ):
        require(
            marker in shell,
            f"root shell marker missing: {marker}",
        )

    for marker in (
        "id: sharedTokens",
        "id: sharedIcons",
        "id: sharedTheme",
        "id: sharedState",
        "id: sharedSurfaces",
        "id: sharedActions",
        "tokens: sharedTokens",
        "icons: sharedIcons",
        "theme: sharedTheme",
        "shellState: sharedState",
        "shellActions: sharedActions",
        "shellSurfaces: sharedSurfaces",
        "sharedState.settleAction(action)",
        "ShellIpc {",
        "MachineActions {",
        "machineActions: sharedMachineActions",
        "HyperLabDesktop {",
        "WorkspaceSurface {",
        "SystemPanel {",
        "OsdSurface {",
        "LauncherSurface {",
        # Operation results are observed once, at the root, and published
        # into the state layer rather than inferred by any view.
        "onActionResult:",
        "onSettled:",
        "sharedState.recordOperation(",
        "reducedMotion: sharedState.reducedMotion",
    ):
        require(
            marker in shell,
            f"shared dependency injection marker missing: {marker}",
        )

    for forbidden in (
        "id: tokens",
        "id: theme",
        "id: state",
        "id: actions",
        "tokens: tokens",
        "theme: theme",
        "shellState: state",
        "shellActions: actions",
        "state.settleAction(action)",
    ):
        require(
            forbidden not in shell,
            f"ambiguous QML self-binding returned: {forbidden}",
        )

    # Dependency injection is explicit. Component additions are reviewed by
    # name instead of a brittle global binding count.
    for marker in (
        "theme: sharedTheme",
        "shellState: sharedState",
        "shellSurfaces: sharedSurfaces",
        "tokens: sharedTokens",
        "icons: sharedIcons",
    ):
        require(
            marker in shell,
            f"shared dependency injection missing: {marker}",
        )


    for marker in (
        "PanelWindow",
        "implicitHeight: bar.tokens.barHeight",
        "exclusiveZone: bar.tokens.barHeight",
        "top: true",
        "left: true",
        "right: true",
    ):
        require(
            marker in bar,
            f"shared bar foundation marker missing: {marker}",
        )

    require(
        "readonly property int barHeight: 37" in tokens,
        "37px shared shell reserve changed",
    )
    require(
        'text: identity.productName' in identity,
        "HyperLab identity marker moved unexpectedly",
    )
    require(
        "claim" in trust
        and "provenanceColor(" in trust
        and "claimed" in trust,
        "trust badge no longer follows the explicit host claim",
    )
    require(
        "id: centeredClock" in context
        and "SystemClock {" in state
        and "import Quickshell.Io" in state,
        "clock/runtime ownership changed",
    )

    require(
        "property var modelData" in bar,
        "Variants delegate lost its modelData injection property",
    )

    # The rail performs no machine operation, so it is never handed the
    # machine action layer. This is the exact wiring defect C9.2 shipped.
    require(
        "machineActions" not in bar,
        "the rail regained machine operation authority",
    )
    require(
        "required property var modelData" not in bar,
        (
            "Quickshell 0.3 runtime-incompatible required modelData "
            "contract returned"
        ),
    )

    combined = "\n".join(
        text(
            "roles/host_desktop_common/files/"
            "quickshell/hyperlab/" + name
        )
        for name in stage["surface_files"]
    )

    for forbidden in (
        "Quickshell.Hyprland",
        "Quickshell.I3",
        "hyprctl",
        "swaymsg",
        "execDetached",
        "MouseArea",
        "ShellCommand",
        "DesktopEntries",
        '["sh", "-c"',
    ):
        require(
            forbidden not in combined,
            f"Phase 2A gained forbidden behavior: {forbidden}",
        )

    for marker in (
        "Install the reviewed shared Quickshell runtime",
        "Verify the reviewed Quickshell API series",
        "Create the shared HyperLab Quickshell config directory",
        "Install the non-active shared HyperLab Quickshell source",
        "Preserve recovery surfaces while the shared role stages Quickshell",
        "community.general.pacman:",
        "/etc/xdg/quickshell/hyperlab",
    ):
        require(
            marker in tasks,
            f"common role deployment marker missing: {marker}",
        )

    # The copy above adds and changes files and never deletes one, so the
    # files of a removed page are taken off the host by name.
    applied = yaml.safe_load(tasks)
    names = [task["name"] for task in applied]
    removal = "Remove the shell files of the removed Sfere page"
    require(names.count(removal) == 1, "the removed page's files stay on an installed host")
    task = applied[names.index(removal)]
    require(
        task["ansible.builtin.file"] == {
            "path": "{{ item }}",
            "state": "absent",
        }
        and task["loop"] == "{{ host_desktop_common_shell_code_plan.removes }}"
        and set(task) == {"name", "tags", "ansible.builtin.file", "loop"},
        "the removal does more or less than take the page's files away",
    )
    plans = [item["shell_code_plan"] for item in applied if "shell_code_plan" in item]
    require(
        len(plans) == 1
        and plans[0].get("removed") == [
            "{{ host_desktop_common_shell_stage.config_root }}/" + name
            for name in REMOVED_PAGE_FILES
        ],
        "the prediction does not name exactly the removed page's files",
    )
    require(
        not set(REMOVED_PAGE_FILES) & {
            path.name for path in (ROOT / "roles/host_desktop_common/files/quickshell/hyperlab").iterdir()
        },
        "the role removes a file that it installs",
    )
    # The old shell needs them until the new one is in place, and the running
    # shell is compared with what is installed after both.
    copy = names.index("Install the non-active shared HyperLab Quickshell source")
    require(
        copy < names.index(removal) < names.index("Refresh the running HyperLab shell")
        and task["tags"] == applied[copy]["tags"],
        "the page's files are not removed between the copy and the refresh, under the same tags",
    )

    for forbidden in (
        "systemctl --user enable quickshell",
        "systemctl --user start quickshell",
        "qs -c hyperlab",
        "quickshell -c hyperlab",
    ):
        require(
            forbidden not in tasks,
            f"non-active stage gained runtime activation: {forbidden}",
        )

    require(
        not list(
            (
                ROOT / "roles/host_desktop_hyprland"
            ).rglob("*.qml")
        ),
        "shared QML leaked into the Hyprland-specific role",
    )

    require(
        not list(
            (
                ROOT / "roles/host_desktop_sway"
            ).rglob("*.qml")
        ),
        "shared QML leaked into the Sway-specific role",
    )

    print(
        "HyperLab shared Quickshell C9 contract: OK"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
