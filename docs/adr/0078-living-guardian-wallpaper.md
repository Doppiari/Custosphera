# ADR 0078 - Render the living Guardian on the host desktop

Status: Proposed

## Context

The host Product wallpaper and both lockers use frames of the original
Custosphera Guardian. The Hyprland desktop needs a living version of the
same composition. Animation must yield to the normal desktop, preserve
the input-transparent layer, and stay off the GPU reserved for Machines.
Sway displays the committed still through the shared wallpaper controller.

## Decision

Compile a byte-for-byte copy of the still renderer's GLSL into the shell
shader directory using [ADR 0068](0068-compiled-shell-shaders.md). A
contract checks source equality, QSB reproducibility and exact 3200x1800
PNG equality at rest on the recorded Mesa renderer.

The existing compositor adapter owns the entire native protocol. Its
`workspace-watch` event reader handles numbered desktop requests on a
separate thread so a slow reply cannot postpone a workspace heartbeat.
It bounds each command socket reply to 400 ms and 64 KiB, checks the
lock and every monitor, and requires exactly one focused monitor with
the requested name. The snapshot rejects repeated workspace fields and
names the output only for one of the nine managed slots. An active
workspace that cannot be decoded, or that repeats a field, gives no
snapshot: the watcher ends and the shell reads the source as unavailable.
Each numbered request includes that slot. In the same batch, the focused
monitor and active workspace must agree with the requested slot and
connector. The active workspace must still have zero windows and no
fullscreen surface, even if a change escaped the event stream. The adapter
asks for the pointer only when the request allows it and the previous
sample of the same output and slot was positive. A slot change cancels
pending samples.

The adapter does this only when `CUSTOSPHERA_GUARDIAN_MOTION` is `subtle`
or `full`. Otherwise the watcher opens no descriptor, starts no thread and
adds nothing to its snapshot. Nothing sets the variable yet, and the shell
sends no request.

The existing telemetry observer checks the parent shell's already-open DRM
descriptors. Both observations must be current. Every observed
DRM descriptor must identify the same root-bus Intel boot VGA device
with the i915 or Xe driver. Telemetry resolves this from kernel device
attributes on the running host. NVIDIA device descriptors,
missing kernel identity, other devices and ambiguous records select the
still. The wallpaper reuses the desktop's OpenGL context and requests no
device or offload. This proposal covers the reviewed Intel laptop device
and falls back on other graphics configurations. The source of driver and
PCI fields is [Linux DRM client usage stats](https://www.kernel.org/doc/html/latest/gpu/drm-usage-stats.html).

Telemetry reports this as the boolean `guardian_gpu`, under the same
variable as the adapter. Otherwise it omits the field and does not look at
the shell's descriptors. The shell does not read the field yet.

## Alternative considered

Opening the native socket directly in shared QML couples every desktop
to Hyprland's paths, batch framing and monitor schema. The original
import and command-name checks missed that coupling. Using the established
reader also keeps the exact resident observer commands in
[ADR 0061](0061-resident-desktop-updates.md) unchanged.

Slices 05 to 08 complete this record.
