# Custosphera by Doppiari — Secure Computing Platform

[Licensing](LICENSING.md) · [Names and logos](TRADEMARKS.md)

[Development entry point](DEVELOPMENT.md)

[![ci](https://github.com/Doppiari/Custosphera/actions/workflows/ci.yml/badge.svg)](https://github.com/Doppiari/Custosphera/actions/workflows/ci.yml)

Custosphera is an open-source compartmentalized workstation platform.
The product was called HyperLab before 2026-11.
The [bootstrap](bootstrap/README.md) installs the encrypted Arch host.
The platform at the repository root configures the KVM/VFIO host and
manages image, Machine and service transactions. The independent
[evidence component](evidence/README.md) records hardware results and troubleshooting.

The physical host stays small. Sway runs on the iGPU, the NVIDIA dGPU is reserved
for VFIO workloads, and services live in VMs rather than on the hypervisor.

## Start here

Since 2026-12-07 this one repository holds the platform, the bootstrap and
installer ISO (`bootstrap/`) and the hardware evidence (`evidence/`); the
former `arch-bootstrap` and `arch-hypervisor-lab` repositories are archived
([ADR 0076](docs/adr/0076-one-custosphera-repository.md)).

Stage 1 installs the encrypted Arch host. Two routes lead there:

- the graphical installer on the
  [development medium](bootstrap/iso/live-installer/README.md): boot it with
  Secure Boot off, join a network, choose the disk and tick the erase
  confirmation, then set the disk passphrase and the passwords. It installs
  the host, copies this repository to `~/Custosphera` and restarts from the
  new disk with the stick still in. At the first start the platform installs
  itself full screen (`preflight.yml`, then `v1-host.yml` twice) and the
  machine restarts into the Hyprland login;
- the [bootstrap instructions](bootstrap/README.md) for the terminal route
  and the official ISO.

Run stage 2 from the product root:

```bash
git clone https://github.com/Doppiari/Custosphera.git
cd Custosphera
ansible-galaxy collection install -r collections/requirements.yml
./verify.sh
ansible-playbook -K playbooks/preflight.yml
ansible-playbook -K playbooks/v1-host.yml --check --diff
ansible-playbook -K playbooks/v1-host.yml
ansible-playbook -K playbooks/v1-host.yml
```

The last run must report `changed=0`, `failed=0` and `unreachable=0` for every
host. A successful CI run is a software result;
hardware support is recorded separately in [the compatibility matrix](evidence/hardware/compatibility.yml).

Level 2b of `./verify.sh` runs `tests/render.yml` with a sudo credential:
`PRIVATESTACK_BECOME_PASSWORD_FILE` (passed by filename; an unreadable file is
a failure), the interactive prompt, or passwordless sudo. With none of them it
still runs every render invariant except the root-only `nft -c` judge
(`--skip-tags privileged`), reports that judge as `NOT RUN` and ends with
`VERIFICATION INCOMPLETE` and exit status 1. A failing check in such a run
still ends `VERIFICATION FAILED`. An incomplete run is not a commit or release
result: release qualification needs a complete run that ends `ALL GREEN`.
`python tests/verify_render_selection_contract.py` runs the verifier with
recording stubs, sudo included, and checks each of these paths.
On a Linux host that permits user and network namespaces,
`CUSTOSPHERA_RENDER_ISOLATED=1 bash verify.sh` runs the same kernel judge
inside a disposable namespace. Its failure still fails verification.

`python3 tools/verify_parallel.py` runs the same checks side by side and ends
with the same verdict and exit status, in about half the time. Use it while
you work; `./verify.sh` stays the reference, for when a result is in doubt.

The required CI validation job also runs the shell structure suite and all five
palette/choices checks from `verify.sh` levels 0f and 0g. Run
`python tests/ci_verify_parity_contract.py` to check their execution parity:
it parses the workflow, executes its run blocks and the local verifier with
recording stubs, compares their arguments, and forces each check to fail in
turn. It also fails every other CI command in turn and requires the six
checks to run anyway, so they stay ahead of the later steps. This fixture
needs no package installation, network or sudo; the actual suites still run
separately in CI and `./verify.sh`.

For a complete Nitro walkthrough, including images, workloads, VFIO and Looking
Glass, follow the [setup guide](evidence/SETUP.md).

### Fast path after the first boot

After the first successful application, the routine reconciliation path is:

```bash
ansible-playbook -K playbooks/preflight.yml
ansible-playbook -K playbooks/v1-host.yml --check --diff
ansible-playbook -K playbooks/v1-host.yml
ansible-playbook -K playbooks/v1-host.yml   # must end with changed=0
```

## The v1 host target

`playbooks/v1-host.yml` is the host that v1 demonstrates and the one release
convergence measures. It imports `lab.yml`, then `host-desktop-hyprland.yml`
with the managed session lifecycle switched on for that import only, then
`host-sleep-guard.yml`. It copies no role.

The Hyprland step stages files: the reviewed Hyprland configuration,
the Custosphera Hyprland and Custosphera Sway sessions in Ly's private catalog, their
user session targets and the Quickshell shell bound to the Hyprland session.
Ly starts on Hyprland until the user saves another choice. The step
starts no compositor or display manager and leaves the global shell
replacement gates closed. Sway, Waybar and the GTK surfaces stay installed and
selectable as the second-choice session. The sleep guard keeps
the host awake while a VFIO Machine runs.

USBGuard, QEMU AppArmor confinement, measured boot, the security plane and
Nitro thermal control are not part of this target. Each keeps its own
playbook and its own status.

## What `lab.yml` owns

`lab.yml` is the laptop laboratory without the Hyprland session and the sleep
guard. It applies the headless foundation first,
then the local Sway desktop, then the Looking Glass host transport. That order is
intentional: Looking Glass is part of the interactive desktop path and must not
become a hidden prerequisite of the recovery host.

`playbooks/lab.yml` imports the complete foundation before adding the
interactive layer. The `host-desktop-sway.yml` and `looking-glass.yml` playbooks remain available for focused
maintenance, while hardware-specific experiments keep their own narrow
entrypoints.

The foundation owns:

- the reviewed Nitro or Predator hardware profile;
- KVM/libvirt and the stage-1 storage contract;
- VFIO boot policy and GPU ownership checks;
- the five trust-domain networks and host isolation;
- the Sfere image-store layout.

The interactive target adds:

- Sway, Waybar and the compact Waybar drawer;
- the full Control Center;
- the host-side Looking Glass/kvmfr transport.

## What stays explicit

Host reconciliation must not create or destroy private workloads. Image import,
VM creation, start, shutdown, reset, destruction, service registration and
recovery therefore remain separate playbooks with their own checks.

Windows installation, the Windows Looking Glass application and the Windows
virtual display also remain guest-side steps. Linux Looking Glass sender support
is still experimental and is not enabled as a persistent service.

## Optional hardware roles

| Role | Playbook | Boundary |
| --- | --- | --- |
| `nitro_sense` | `playbooks/nitro-sense.yml` | Native-first Acer Nitro thermal controls with an explicit, reversible Linuwu-Sense driver opt-in. |

`nitro_sense` is never imported by `foundation.yml` or `lab.yml`. It can replace
`acer_wmi`, so its refusal, recovery and hardware-test procedure is documented
separately in [`docs/nitro-sense.md`](docs/nitro-sense.md).

The dependency graph lives in [`group_vars/all/bricks.yml`](group_vars/all/bricks.yml). [`docs/brick-catalog.md`](docs/brick-catalog.md) explains why each brick exists and which prerequisite stamp protects its boundary; [`docs/playbooks.md`](docs/playbooks.md) maps those bricks to the operator entrypoints.

## Hardware status

The Acer Nitro 5 with RTX 3060 Mobile is the reference machine for the current
release work. Host VFIO and the accelerated Arch guest have real Nitro evidence.
The Linux Looking Glass video path has also been demonstrated end to end, while
final session-persistence and input-return checks remain open.

The Acer Predator Helios 300 with RTX 3070 Mobile has a reviewed profile, but it
does not become a full compatibility claim until the same frozen repository
commits that pass Nitro are replayed on Predator.

Current hardware evidence belongs in the [evidence component](evidence/README.md).

## Release status

No version has been released. [`CHANGELOG.md`](CHANGELOG.md) lists the
unreleased changes across the product components, and the
[draft v1 release notes](docs/release-notes-v1.md) say what v1 is meant to
include, what can be installed today and what must happen before a release.

## Repository map

- `bootstrap/`: stage 1, the encrypted Arch installer, its ISO and the
  graphical planner, with its own `verify.sh`;
- `evidence/`: the independent hardware evidence and compatibility matrix;
- `release/`: acceptance manifests for release campaigns;
- `tools/`: the shell's helpers, renderers and verifiers;
- `playbooks/`: broad targets and explicit lifecycle transactions;
- `roles/`: one responsibility per role;
- `group_vars/all/`: shared policy and hardware-independent intent;
- `images/`: public image manifests and provenance policy;
- `vm-specs/`: declared workload instances;
- `service-specs/`: service identity and lifecycle ownership;
- `schemas/`: validated input contracts;
- `tests/`: refusal, render, schema and structural contracts;
- `docs/`: operator and architecture notes;
- `problems/`: failures that changed a contract or implementation.

Operator and architecture references:

- [`docs/desktop.md`](docs/desktop.md) — Sway controls, resident surfaces and themes;
- [`docs/hardware-profiles.md`](docs/hardware-profiles.md) — reviewed laptop boundaries;
- [`docs/network-reconciliation.md`](docs/network-reconciliation.md) — network ownership and drift handling;
- [`docs/arch-dev-acceleration.md`](docs/arch-dev-acceleration.md) — accelerated Arch guest policy;
- [`docs/guest-workspace-shell.md`](docs/guest-workspace-shell.md) — the guest workstation desktop: Desks, projects, launcher and keys;
- [`docs/performance-security-contract.md`](docs/performance-security-contract.md) — performance tuning under a fixed host security floor;
- [`docs/nitro-secure-boot-acceptance.md`](docs/nitro-secure-boot-acceptance.md) — Nitro Secure Boot enrollment, recovery and hardware acceptance;
- [`docs/golden-image-control-center-contract.md`](docs/golden-image-control-center-contract.md) — golden-image discovery and Control Center lifecycle contract;
- [`docs/golden-image-workbench.md`](docs/golden-image-workbench.md) — adopting a workstation and capturing, generalizing and sealing it as a Golden Image;
- [`docs/first-machine.md`](docs/first-machine.md) — creating a Machine from the `workstation-dev` Template;
- [`docs/c10-machine-factory-contract.md`](docs/c10-machine-factory-contract.md) — Golden Image, Template and Machine lifecycle, the Machine registry and GPU handoff policy;
- [`docs/gpu-handoff-policy.md`](docs/gpu-handoff-policy.md) — the per-boot GPU contamination ladder, its policy surfaces and the field vocabulary;
- [`docs/nitro-control-backend.md`](docs/nitro-control-backend.md) — privileged Nitro broker boundary and runtime protocol;
- [`docs/nitro-control-panel.md`](docs/nitro-control-panel.md) — normal-user Nitro Control Board and desktop-theme integration;
- [`docs/visual-trust-contract.md`](docs/visual-trust-contract.md) — semantic trust colors and their separation from appearance themes;
- [`docs/theme-system.md`](docs/theme-system.md) — declarative theme registry, the Trust Model theme and host-owned presentation provenance;
- [`docs/hyperlab-shell.md`](docs/hyperlab-shell.md) — the Sfere shell: surfaces, design system and presentation boundaries;
- [`docs/wallpaper-art-direction.md`](docs/wallpaper-art-direction.md) — the generated product identity assets and the rules any wallpaper keeps;
- [`docs/nitro-arch-dev-vfio-campaign.md`](docs/nitro-arch-dev-vfio-campaign.md) — ordered Nitro VFIO campaign;
- [`docs/windows-image-workshop.md`](docs/windows-image-workshop.md) — Windows image sealing;
- [`docs/linux-iso-workshop.md`](docs/linux-iso-workshop.md) — ISO-to-qcow2 handoff;
- [`docs/service-vm-contract.md`](docs/service-vm-contract.md) — service registration and recovery;
- [`docs/service-slots.md`](docs/service-slots.md) — intentionally inert service identities;
- [`docs/jellyfin-appliance.md`](docs/jellyfin-appliance.md) — reference guest appliance;
- [`docs/release-evidence.md`](docs/release-evidence.md) — frozen commits and hardware gates;
- [`docs/roadmap.md`](docs/roadmap.md) — milestones and remaining campaigns;
- [`docs/historical-audit-m0.md`](docs/historical-audit-m0.md) — historical baseline before lifecycle work.

## Compatibility namespace

Some installed state still uses `/etc/privatestack`, `/var/lib/privatestack` and
older `privatestack-*` helper names. Those names are compatibility interfaces
consumed by the bootstrap contract, brick stamps and existing installations.
They are not the public project name and are not renamed casually. A future
namespace migration must read the old state, write the new state and prove a
safe upgrade path before the old paths are removed.

## Development rules

Roles own mechanisms. Checked-in data owns policy. Playbooks define order.
Comments should explain a boundary or a non-obvious failure mode, not narrate
what an Ansible module already says.

A change is not finished because a static test passes. Hardware claims require
the named laptop, the exact repository commits and the matching evidence gate.

[`CONTRIBUTING.md`](CONTRIBUTING.md) explains how to prepare a machine for the
checks, run them, keep a change small and refusal-first, and what evidence to
give the maintainer.

## Author

[importriri](https://github.com/importriri) is the author and maintainer.

## License

Original Doppiari work in this repository is available under
[GPL-3.0-or-later](LICENSE); [`LICENSING.md`](LICENSING.md) explains the
scope. The Custosphera and Doppiari names and logos follow the
[names and logos policy](TRADEMARKS.md).

File origins, third-party licences and the items whose provenance or
permission is still pending:
[`docs/third-party-licences.md`](docs/third-party-licences.md).
