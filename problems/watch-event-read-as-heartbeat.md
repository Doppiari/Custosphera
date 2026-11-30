# A libvirt event reached the shell as a heartbeat

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the hyperlabctl component suite
and `tests/hook.bats`; software-verified. Nitro observation of the
installed stream is pending.

## Symptom

The seal's lifecycle motion needs to tell a confirmed domain reboot from
nothing at all. With the `hyperlabctl` suite's `RecordedRunner`, a recorded
`event 'reboot' for domain 'win11clean-valley'` and a recorded heartbeat
timeout gave byte-identical `hyperlabctl watch` output, for every field the
shell or the bar reads (`summary`, `trust`, `ram`, `gpu`, `vms`).

## Cause

`WatchCommand.run` used the result of `virsh event --all --timeout N` only
to decide whether to go on: a successful read and a timeout both resumed
the loop, and `_emit` rebuilt the status document and printed the selected
field. What libvirt said, and which domain it named, was read and thrown
away. A consumer could only compare two status documents, and two reads
that differ are not an event: a domain can stop and start between them, or
a read can fail.

The GPU source had the same gap. It reported a snapshot (`ids`, `devices`,
`driver`, `bound`, `held_by`) with no transaction, and the qemu hook printed
its ladder refusal only to stderr, where libvirt passes it to whoever ran
the start and nobody else.

## Correction

`hyperlabctl/events.py` parses the stdout of the same `virsh event` call
against virsh's C-locale formats. Each `watch` line carries `wake`
(`start`, `heartbeat`, `event`), the parsed `events` and a
`gpu_transaction`: `lent` and `returned` facts, each confirmed by a
lifecycle event and the GPU read on the right side of it, and the last
ladder refusal the hook recorded. The hook now writes that refusal to
`/run/gpu-handoff/refused` under its lock, by `mktemp` and rename, without
changing any decision. The payload is described in
[`docs/hyperlab-shell.md`](../docs/hyperlab-shell.md#the-status-stream-what-woke-it)
and the record in [`docs/gpu-handoff-policy.md`](../docs/gpu-handoff-policy.md).

## Regression proof

`tools/hyperlabctl/tests/test_watch_events.py` replays the reproduction:
the reboot and the heartbeat now differ only in `wake` and `events`, for
every field. It pins one event per kind, unknown events without a domain,
heartbeats without events, the domain taken from the event rather than the
inventory, and two differing reads without an event yielding no event and
no fact. `tests/hook.bats` proves the record is atomic, never written
through a symlinked record or a redirected state directory, and leaves
`trust` byte-identical. The mutations are in
`tools/hyperlabctl/MUTATIONS.md` and `tests/MUTATIONS.md`.

Not proved here: the installed stream on Nitro, with a real reboot, a real
destroy and a real refused start.
