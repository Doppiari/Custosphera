# A previous desktop could authorize the new renderer

An Intel observation remained current for the normal telemetry interval
even after the desktop moved to another output. The new surface could
therefore load its shader before any observer had seen its graphics
context. A late reply could restore the old authorization even if the
shell cleared its boolean during replacement.

A change of focused output now invalidates the observation. Telemetry
captures the generation when a poll starts and applies the renderer
reading only to that generation. A poll that is running keeps the
generation it started with, and its end asks again when the generation
has moved. Other telemetry remains independent.

The `guardian-renderer` scenario of
`tests/host_quickshell_runtime_contract.py` switches outputs while a poll
is in flight. The late positive answer is refused, a fresh negative one
too, and only a fresh positive one names the new output.

No surface draws the Guardian yet. The desktop that will draw it must
invalidate the observation for its own changes (screen, geometry, scale,
window, scene graph) and after its first frame; that is checked when it
exists.
