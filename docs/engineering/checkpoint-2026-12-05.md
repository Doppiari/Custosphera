# Custosphera and Fabrisphera engineering checkpoint

GitHub retained the existing public stage-2 repository under
[Doppiari/Custosphera](https://github.com/Doppiari/Custosphera), ID 1317575677,
with `main` unchanged by the rename. The old Git URL redirected to the same
HEAD in the post-rename check. The local remote and active source references
were updated. Historical planning records and frozen revisions retain their
provenance. Working directories, service names and VM data were not migrated.

[Doppiari/Fabrisphera](https://github.com/Doppiari/Fabrisphera) is public on
`main` at `e0fbd70aed0d6ed5f7208181a84b2ef09aaca54f`. The branch passed
[GitHub CI](https://github.com/Doppiari/Fabrisphera/actions/runs/47522044173).
The staged tree and initial history were scanned for secrets before publication.
The engine ran the Custosphera evidence verifier and read-only agent navigation.
The Tk client displayed their actual results. An executable release package,
autonomous worker scheduling and legacy live-state migration are pending.

The three product worktrees for this change are siblings in
`custosphera-engineering`, on `feature/icm-engineering-context`. No original
user edits were included. The [licensing transition](licensing-audit.md)
records the GPL/AGPL scope and outstanding distribution evidence. The
[route catalog](context.json) resolves into 12 routes and 72 mapped edges
through the public Fabrisphera engine. The [prior audit and benchmarks](audit.md)
record the first measured version before the additional installer route.

The [V1 checklist](../roadmap.md) now records 19 installation and usability
gates under release qualification. V1 retains its 43 completed boxes and
increases from 77 to 96 total. The bootstrap worktree contains the discovery
and planning CLI and the Italian/English GTK 4 preview. A native Wayland
smoke test on Nitro mapped the window and exported the same planning result. Six fixture tests cover
protected storage, the GPU planning limit, unknown firmware, invalid target
selection and the storage command. Production ISO contents and boot paths
remain unchanged. Disposable UEFI installation, a real GUI install, signed
standalone distribution, Nitro/Predator acceptance and Windows-user testing
require later gates. Media Studio still refuses official recording.

Checked: full bootstrap verifier with producer/consumer gates at the
pre-preview checkpoint, latest planner and documentation contracts, evidence
repository verification, both release manifest versions, cross-repository
profile checks, schema, CI parity and three focused socket/display contracts
rerun outside the sandbox. The full platform run encountered sandbox
permissions in socket/display tests. A full valid platform result is required
before merging the staged work. See the [release evidence](../release-evidence.md).

The installed supervisor retains its parked worker and queue. The earlier
checklist and Custode branches were already based on `3b491ab60b`. Neither
their worktrees nor the installed system were changed. Resume integration
from the isolated worktrees after the repository gates, then validate the
shared executor against disposable UEFI media before permitting any physical
installation.

## Approved visual handoff and consolidation rehearsal

The owner-approved package was checked against its complete checksum ledger.
The isolated browser walkthrough exercised the seven prototype screens,
both Map planes, network and Machine navigation, the five installer
steps, zoom and keyboard selection, six Fabrisphera destinations and a narrow
viewport. Design fixtures are illustrative.

The exact corporate SVGs are owned by the studio's versioned brand
manifest. Rendered assets were reproduced byte for byte, including small
PNG icons. The local site candidate serves the studio and two independent
product pages in Italian and English. Its build, HTML checks, links and
desktop/mobile browser checks passed. Homepage checks included keyboard
skip navigation and axe WCAG A/AA. Fabrisphera's local visual branch
displayed a real exit-0 evidence check from SQLite.

Custosphera now has a candidate Interactive Map entry in its native
workspace. It uses existing source freshness and opens the existing
generation-checked Machine pane. The standalone preview captured the actual
Nitro inventory with five networks, a focused network and a Machine. The
Qt Quick software renderer's process used 73,444 KiB RSS and accumulated
zero CPU ticks in one four-second idle sample (100 ticks per second).
This observation covers the isolated preview. Compositor and GPU
qualification require later evidence. The Guardian was rendered in the
GTK preview and in static host, sleeping and built-in network variants.

The monorepo rehearsal completed the history-preserving imports, with
exact tree identity verified at the import point. The latest candidate
`58d1dd0` preserves mandatory bootstrap/storage CI and path-filtered
independent evidence validation. The 102 bootstrap Bats cases, temporary
LUKS checks and separate evidence verifier passed. The newly added archive
test covers both a standalone checkout and a bootstrap subtree without
including platform or evidence files. See [migration notes](monorepo-migration.md)
for active dependencies and outstanding gates.

Raw private captures and logs are kept in local engineering state with a
checksum ledger. No product main, deployment, legacy repository, or
official recording transitioned to this candidate. Follow the
[design handoff](design-handoff.md) and [V1 checklist](../roadmap.md) for
full-session, accessibility, guest provisioning, trusted badge, live
sys-net, ISO and hardware requirements.

## Guardian host artwork and compositor lock

The static host wallpaper, fitted Swaylock image and transparent Hyprlock
symbol now stage through the reviewed shared role. The current three PNGs
were regenerated twice byte for byte with librsvg 2.62.3. The host identity
contract also reproduced the eight retained Isolation Ring rollback images
pixel for pixel. There is no new runtime rendering dependency.

A disposable headless Sway compositor displayed each locker at 1280×720,
3440×1440 and 1080×1920. Hyprlock received the Wayland lock acknowledgement
at each size. Swaylock's dedicated image and manually selected solid
fallback were captured in that isolated environment. The fallback was
graphite across every pixel. A command fixture also invokes the real shared
wrapper against an inert locker for a missing asset, a directory in its
place and a valid static asset. Missing assets do not select anything
from the desktop rotation. The nonprivileged Ansible rendering suite
completed with 104 successful tasks and zero failures. The individual
desktop, Recovery Control Center and Hyprland parity contracts passed.

These captures establish the layout and isolated lock surface behavior.
Physical lock and unlock with normal PAM, the installed compositor sessions
and host/guest workloads still require controlled acceptance. The platform
worktree was staged without changing the installed sessions.

## December 6 follow-up

The Hyprland workstation role stages a built-in Guardian keyed by the
Machine's managed network declaration. A fresh profile selects Guardian.
Existing choices survive reconciliation. A local file picker and Restore
Guardian are wired through the guest controller. The six guest PNGs and
three host PNGs reproduced byte for byte. Ansible staging accepted `dev`,
stayed idempotent on a second apply, selected neutral for an unbundled network
and refused an invalid name without changing the previous asset.

In disposable headless Wayland, awww rendered the blue Guardian at session
start. Zenity selected a personal image using a virtual keyboard. Staging
the orange network variant and restarting the session preserved that image.
Restore then rendered the orange Guardian. The lock image was unaffected.
The permission-restricted sealed VM image was unreadable to the operator in
the preflight, so this run supplies isolated graphical evidence only.
Use the approved disposable guest workflow for the actual Machine Factory
first-login check. Windows and other desktop environments remain unverified.

The Map's network detail now exposes RX and TX interface rates from
comparable samples of the existing inventory. Qt Map and Sfere live-layer
contracts passed. Two read-only Nitro observations 4.56 seconds apart yielded
three comparable networks, all with activity. The observations establish
availability of network counters on the host. sys-net routing, directional
path telemetry and physical compositor acceptance remain their own gates.
An isolated native Qt capture rendered actual counters with Machine names
omitted. A separate keyboard regression test covers opening a search result
from another network while a Machine detail is active and returning to the
original detail on Escape.

Local screenshots and check logs are under `guest-guardian-2026-12-06` in the
engineering state. The original host and workers remain in service. No
deployment, publication or privileged hardware check was performed.

## Custom network appearance

The optional `network_domains[].visual_color` now feeds the Map's existing
read-only network inventory and the strict guest provisioner's network
declaration. The five bundled colors keep precedence. A declared custom
color renders a temporary Guardian PNG on the Ansible controller. The
existing guest configuration receives one asset through the same pinned SSH
transport. This field carries presentation data. Routing, GPU trust and
host-authored provenance continue to use their existing inputs.

The local Ansible staging test rendered `project.lab`, kept the second
pass at `changed=0` and refused a malformed RGB or invalid path component
before replacing the existing default. A fresh dry run left the guest path
absent. The fixture also checked the canonical Dev color and the neutral
fallback. Qt navigation tests and 2,323 CLI assertions passed. Evidence and
the example custom PNG are in `guest-guardian-custom-2026-12-06` in the
private engineering state. Custom-network Machine Factory first-login
acceptance still requires an eligible disposable guest.

The focused runtime inventory test parsed the color through Ansible's real
INI reader. Its malformed-input retry preserved the earlier inventory and
SSH pin byte for byte. The full inventory contract passed its pin replacement,
concurrent publication and failed-publication cases. All 62 shell scenarios
passed. The separate installer planner passed ten safety fixture tests,
including equal-size disk replacement detection. Executing a full
installation remains an open gate.

All 25 acceptance CLI cases passed for each of the two manifest schema
versions. These software tests exercised the validators and their refusal
paths with temporary fixtures. Physical acceptance records are still pending.

## UEFI installer and storage evidence

The bootstrap exposes the EFI partition size through a read-only command.
The version 3 planning manifest uses that value and refuses disks that cannot
hold both the EFI partition and the system partition. The Italian and English
GTK views rendered the refusal with a fixture disk. Earlier saved plan
versions need a fresh scan.

The matching candidate storage path ran twice in a disposable KVM guest
booted in UEFI from the SHA-256-pinned, unsigned development ISO. The second
read-only CD supplied the working-tree code and a signature-verified Python
package. The planner detected the 512 MiB virtual disk, rejected it and the
optical medium, and revalidated an unchanged plan while refusing an edited
authorization. Both runs exercised actual GPT, LUKS2, Btrfs, and the dedicated
VM-store contract, and cleaned up the fixture mappers. The virtual target disk
kept its original hash. The full installation and boot of the resulting
system remain open, as do the physical and frozen-release gates.

The bootstrap verifier passed 13 planner tests and 101 Bats cases with the
platform's real storage-contract consumer required. Its separate LUKS2 header
test also passed. The first emulated VM run timed out during encryption.
The KVM rerun completed both storage passes and clean guest shutdown.

The VM result, test commands, input hashes and screenshots are in
`custosphera-uefi-2026-12-06` in the local engineering state. See the
[V1 installation gates](../roadmap.md#v1-installation-and-accessibility-gates).

### Graphical live preview

The shared bootstrap now reviews an unchanged clean-install plan against
current firmware and disk observations. Its partition preview calls the
actual GPT operation in pretend mode. An offline UEFI run passed four checks,
including the proposed partition layout and the refusal to begin installation
without a network connection. Both file-backed disk images retained their hashes.

The bootstrap emits version 1 JSON stage events on a separate descriptor
when requested. The events contain stage names and results. The existing
terminal prompts still govern disk authorization and credentials. A reviewed
plan now collects and verifies the root encryption passphrase before the
final attachment check and partitioning. The regression test rejects a
mismatched pair before any partition operation.

An unprivileged user ran the GTK preview under Cage and Wayland in the
UEFI KVM guest. Pacman verified the signatures of the 132 additional
packages from the pinned Arch snapshot. The GUI reviewed the virtual
disk and displayed the proposed EFI and encrypted Btrfs partitions in
Italian. The virtual disk hash remained unchanged. The updated bootstrap
verifier passed 17 Python tests and 104 Bats cases, followed by its separate
LUKS2 header checks.

The single-image preview also passed its UEFI boot and GTK checks. A
dry run from an exported plan exercised the actual disk confirmation and
attachment recheck. The offline fixture simulated the network prerequisite.
The later real storage replay used verified GPT UUID links for the two
targets and left a third disk with duplicate partition labels byte-for-byte
unchanged. The full bootstrap verifier in the candidate passed 18 Python and
108 Bats tests and its LUKS2 header checks.

The screenshot, package hashes and test logs are in
`custosphera-graphical-2026-12-06` in the local engineering state.
The single unsigned optical image also opened GTK after UEFI boot without
console input. The harness pressed Enter once at the firmware boot menu.
The disposable target retained its SHA-256 hash.
The GUI still provides planning and diagnostics. A graphical execution
path through both installation stages and a successful boot of the
installed desktop are required before replacing the Arch USB.

### Installed base system in disposable UEFI

The pinned Arch snapshot resolved 192 packages for the base install.
All package signatures were verified. A network-disabled QEMU guest used
an offline package repository and a new 12 GiB virtual disk. It completed
pacstrap, generated the initramfs, installed systemd-boot, signed boot files
and wrote the stage-2 storage contract. A restart with both optical images
removed ran Linux Hardened from `cryptroot[/@]` on Btrfs after the test
passphrase was entered. The proof added a serial console option and a
test-only boot service. Firmware enrollment and complete stage-2 desktop
deployment remain independent gates.

The installed system then booted a disposable disk overlay and passed the
real stage-2 storage consumer and `playbooks/preflight.yml --check` with
the explicit no-passthrough profile. The test read existing Pacman indexes
offline and used the complete versioned platform tree. Ansible reported
`failed=0` and `unreachable=0`. It did not apply the desktop.

## Consolidation and ecosystem verification

The current [monorepo integration candidate](monorepo-migration.md) incorporates
the development snapshots and keeps the original repository ancestry. Its
CI reads the independent compatibility record directly. The bootstrap and
release proof tests validate component boundaries and the common product
revision. Fabrisphera verifies the monorepo catalog through the same engine
used by its CLI and GUI, with 15 routes and 72 mapped edges. The three
separate worktrees also passed catalog validation.

The three site master SVGs match the owner's handoff byte for byte. The site
candidate passed its tests and local HTML validation on 32 pages. Media Studio
passed six local tests. The native Interactive Map passed eight Qt test
entries including keyboard navigation, dynamic layout and source freshness.
The public site, active supervisor and recording readiness gate still require
their established deployment and acceptance procedures.

The shell candidate reads Custosphera from the shared product name and
opens the existing Machine Factory from current Map inventory. The deployed
shell and the running window-provenance task stay on their own worktrees.
The kernel accepted the rendered firewall rules with `nft -c` inside a
disposable network namespace. The complete rendering suite reported
105 successful tasks and zero failures.
