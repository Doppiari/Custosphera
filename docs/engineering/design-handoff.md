# Owner-approved visual handoff

The 2026-12-05 Doppiari design handoff and its checksum ledger are the source
for the approved artwork and interaction reference. The implementation uses
the existing [Custosphera V1 checklist](../roadmap.md). The reference HTML
uses simulated data and provides no evidence of deployed routing, isolation
or successful installation.

## Native implementation slice

| Area | Source | Current validation |
| --- | --- | --- |
| Guardian wallpaper | `tools/wallpaper/render_guardian.py` | Original silhouette and geometry checked by SHA-256. Deterministic SVG rendered in software for host and the five built-in network identities. Sleeping variant renders locally. |
| Interactive Map | `roles/host_desktop_common/files/quickshell/hyperlab/interactive-map/`, `tools/interactive-map/preview.py` | Qt Quick tests cover layout expansion, selection, zoom, search and refusal to infer routes/attachments. Xvfb displayed the complete design fixture and a separate read-only Nitro snapshot. |
| Installer | `arch-bootstrap` planner and GTK frontend | The Guardian was rendered in Xvfb on the existing read-only review screen. Storage tests cover stale and protected disks. |
| Studio and Fabrisphera | Separate product and site candidates | The site is the source of the versioned brand manifest. Product assets have local copies and recorded source hashes. |

To open the local map from this checkout, run
`python3 -B tools/interactive-map/preview.py`. Use `--demo` for the
approved design fixture, identified onscreen. The inventory path calls the
existing JSON readers for networks and Machines. It accepts known network
declarations, displays a Machine association only when the current runtime
inventory records that attachment, and marks sys-net as planned according to
[ADR 0042](../adr/0042-network-device-machine.md). The snapshot does not contain evidence of
Internet routing or packets. Dashed host-management lines identify the
networks in its administrative inventory. Solid network-to-Machine lines show
attachments and carry no traffic claim. The standalone map opens no connections or privileged actions. The
candidate shell also exposes the map from its existing workspace. The
shell view reads the current validated inventory and opens the existing
generation-checked Machine management pane. It never uses the design
fixture or the standalone snapshot.
When network and Machine inventories are current, the shell's network detail
shows received and sent interface rates from two comparable libvirt counter
samples. An observed zero is shown as zero. Missing, stale, reset or
unmatched counters show as unavailable. These rates are per network and carry
no information about the route or destination of packets.

Open the wallpaper preview with
`python3 -B tools/wallpaper/render_guardian.py --domain dev > guardian-dev.svg`.
For additional managed networks, `visual_color` in `network_domains` supplies
the color to the Map and to Guardian rendering on the Ansible controller.
The Hyprland workstation profile uses the Machine's
declared network from the existing managed inventory as its presentation
identity, independent of additional attachments. It uses neutral artwork
if the declaration provides neither a built-in variant nor a custom color.
Fresh guests receive the
managed Guardian and existing wallpaper choices are retained. The fixed
corporate logo remains jade. Actual trust and provenance come from the
platform's existing checks.

A disposable Wayland session exercised first wallpaper application, selected a
personal image in the actual file picker, changed the staged network variant,
started a new session and restored Guardian. The personal image survived the
change. Real Machine Factory first login remains a separate acceptance gate.

The older roofed or hooded guardian, alternative official wallpaper families,
glass/planetary/orbital/Atlas topology and motherboard compositions are
historical. Their runtime implementation, evidentiary references and
commits still describe what shipped at the time. Machine Factory, locks,
provenance, hardware, sys-net, sys-usb, accessibility and recording gates
remain governed by the V1 checklist.

## Pending validation and integration

The native workspace entry still needs full-session and physical review.
Topology changes from the shell replace the mapped inventory. Creating,
importing and cloning through the map and route-specific telemetry require
further work. Complete keyboard and screen-reader acceptance, localization, and
separate CPU/GPU/memory tests before release. The guest controller is
wired for first login and custom choices in the Hyprland candidate.
Real Machine Factory first-login acceptance, additional guest desktops,
host-authored window badges and the living wallpaper lifecycle remain open.
The candidate host desktop and lock now stage the approved static Guardian
through the existing host roles. See [wallpaper and lock artwork](../wallpaper-art-direction.md)
for layout, regeneration and the remaining physical lock qualification. The still previews do not authorize an install or a media release.
