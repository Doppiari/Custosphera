# The Guardian GPU proof belongs in host telemetry

The first version of the living wallpaper checked DRM descriptors and PCI
identity in the workspace adapter. The workspace/theme contract rejected its
added sysfs access. That adapter owns compositor observations and the hardware
reads belong to the existing host telemetry bridge.

The adapter reports whether the focused workspace is empty and clear of
fullscreen. Telemetry supplies a separate boolean backed by the shell's
existing render descriptors. The shell's state reads both and no surface
uses them yet; it must have fresh positive reports from both before it can
animate.
