# An ambiguous DRM identity could enable the Guardian

The first version of the renderer check in the telemetry bridge read only
tab-prefixed fields and used their last word. A second driver field separated
by a space could disappear, and a value ending in `i915` could hide another
driver name. The telemetry declaration also listed only the base readings,
leaving the renderer field outside the schema test.

Each render descriptor must now provide exactly one complete driver
value and one complete PCI address. `tests/guardian_desktop_contract.py`
supplies duplicate fields with mixed whitespace, extra tokens and malformed
addresses. `tests/host_quickshell_telemetry_contract.py` runs the snapshot with
both probe outcomes and checks the exact keys and boolean type in both moving
modes, and that no other mode probes at all.
