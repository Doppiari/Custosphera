# The Guardian could move behind a covered workspace

The snapshot decoder used the last copy of any repeated JSON field. A
report with two windows followed by zero could therefore identify an
empty desktop. A missing workspace number could also authorize motion.

A valid initial snapshot had a second problem. The event subscription
began after that snapshot, and a delayed or missed event could leave the
same connector focused while a different workspace covered the desktop.
Checking the lock and monitors alone kept renewing the old observation.

The first repair went too far the other way: it read a broken active
workspace as an empty one. The wallpaper stayed still, but the snapshot went
out, and the shell counted a source it could not read as healthy.

The adapter now rejects repeated fields, and an answer that is broken or is
not an object, by failing: no snapshot goes out, the watcher ends, and the
shell reads the source as unavailable, keeps the age of the last good reading
and starts the watcher again. A workspace outside the nine managed slots is a
valid answer with no active slot. Each desktop sample includes the active
workspace in the bounded compositor batch. Both the focused monitor
and the current workspace must name the requested slot. The workspace must
also name that connector, report zero windows and rule out fullscreen.

`tests/guardian_desktop_contract.py` sends ambiguous JSON through the whole
adapter, and `tests/host_quickshell_runtime_contract.py` ends the watcher and
checks the source's state and age, then its recovery. The desktop does not ask
for samples yet; what it does when a workspace changes without an event is
checked when it does.
