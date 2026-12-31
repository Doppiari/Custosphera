# Owner-approved visual handoff

The 2026-12-05 Doppiari design handoff and its checksum ledger are the source
for the approved artwork and interaction reference, except where the owner's
decisions of 2026-12-08 replace them. The implementation uses
the existing [Custosphera V1 checklist](../roadmap.md). The reference HTML
uses simulated data and provides no evidence of deployed routing, isolation
or successful installation.

## Owner decisions of 2026-12-08

[`tools/brand/manifest.yml`](../../tools/brand/manifest.yml) is the one design
manifest. It records:

- **Avatar 01** (`tools/brand/custosphera.svg`, exact geometry) is the
  official logo for icons, window provenance, the installer, the website and
  the documentation. `tools/brand/build_avatar.py` derives the PNG sizes, the
  favicon, the one-colour and light-background forms and one variant per
  network, where only the held sphere takes the network colour.
- **The original procedural hooded Guardian** of the owner's mockup
  (`tools/wallpaper/guardian/shaders/guardian.frag`) is the wallpaper, the
  sleeping lock artwork and the centre of the overview. Its stills are the
  host, lock and guest wallpapers; motion and reduced motion are autopilot
  brief 003. The cat-like Guardian of 2026-12-05 is rejected and survives
  only in Git history.
- The tagline is **"Guardian of Spheres."** / **"Custode delle sfere."**.
- **One Interactive Universe** replaces both the Sfere seal and the separate
  transit map: the Guardian as the host, procedural network Spheres, named
  Machine nodes, sys-net and the Internet above, Environments, Internet and
  Host control modes, real inventory only.
- **Spheres** are networks the user creates, colours, edits and deletes
  safely; Clean, Dev, Dirty, Lab, Services and Staging are recommended,
  removable defaults.

The Doppiari logo and Fabrisphera are unchanged.
`tests/brand_identity_contract.py` checks the avatar, its copies and exports,
the taglines and the absence of the rejected art;
`tests/guardian_wallpaper_contract.py` checks the stills and the composer.

## Native implementation slice

| Area | Source | Current validation |
| --- | --- | --- |
| Guardian wallpaper | `tools/wallpaper/render_guardian_stills.py`, `tools/wallpaper/render_guardian.py` | Stills of the original Guardian shader for the host, the lock, the five built-in networks and neutral, drawn by Mesa's software rasteriser and pinned by SHA-256. A custom network colour is composed in pure Python within a level of a real render. |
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
attachments and carry no traffic claim. The standalone map opens no connections or privileged actions.

Until 2026-12-30 the shell also showed the map, in the Sfere page of its
workspace. That page was removed and no page shows the map now: the preview
above is the way to see it. The shell view, `InteractiveMapSurface.qml`, stays
in the source with its [tests](../../tools/interactive-map/README.md). It reads
the current validated inventory and opens the existing generation-checked
Machine management pane, and never uses the design fixture or the standalone
snapshot. With current network and Machine inventories its network detail
shows received and sent interface rates from two comparable libvirt counter
samples. An observed zero is shown as zero. Missing, stale, reset or
unmatched counters show as unavailable. These rates are per network and carry
no information about the route or destination of packets.

Compose a wallpaper with
`python3 -B tools/wallpaper/render_guardian.py --domain dev --png-out guardian-dev.png`.
For additional managed networks, `visual_color` in `network_domains` supplies
the color to the Map and to Guardian rendering on the Ansible controller.
The Hyprland workstation profile uses the Machine's
declared network from the existing managed inventory as its presentation
identity, independent of additional attachments. It uses neutral artwork
if the declaration provides neither a built-in variant nor a custom color.
Fresh guests receive the
managed Guardian and existing wallpaper choices are retained. The corporate
avatar keeps its silver sphere. Actual trust and provenance come from the
platform's existing checks.

A disposable Wayland session exercised first wallpaper application, selected a
personal image in the actual file picker, changed the staged network variant,
started a new session and restored Guardian. The personal image survived the
change. Real Machine Factory first login remains a separate acceptance gate.

Alternative official wallpaper families,
glass/planetary/orbital/Atlas topology and motherboard compositions are
historical; on 2026-12-08 the owner brought back the original hooded
Guardian and rejected the cat-like one. Their runtime implementation, evidentiary references and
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
