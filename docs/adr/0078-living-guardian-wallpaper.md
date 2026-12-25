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

Slices 03 to 08 complete this record.
