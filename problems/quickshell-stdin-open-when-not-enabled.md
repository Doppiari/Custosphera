# `stdinEnabled: false` did not keep the shell from writing

The workspace watcher's standard input follows the motion setting:
`stdinEnabled` is true only when `CUSTOSPHERA_GUARDIAN_MOTION` is `subtle`
or `full`. The first version of the shell's state relied on that flag to
stay silent with the setting off.

Quickshell 0.3.1 does not close the pipe of a process whose `stdinEnabled`
was never true. `write()` still reaches the process; only a change from
true to false closes the pipe. Tried on 2026-12-28 with `cat` as the
process: a line written with `stdinEnabled` unset came back on its output,
and after a change to false the process read the end of its input.

No request was written this way. With the setting off neither the adapter
nor the telemetry bridge gives the answers a request needs. But the shell's
only rule of its own was a flag that does not do what its name says, and an
adapter without the setting reads no request: the line would have stayed in
the pipe under a number that looked asked.

The setting is now a term of `guardianOutput` in `ShellState.qml`. Off
names no output, and `requestGuardian` writes only for a named output, so
it returns 0. The `guardian-off` scenario of
`tests/host_quickshell_runtime_contract.py` gives the state the answers
that only helpers with the setting would give, and requires no output, no
request and no poll. Its stand-in for the watcher records every `write()`
whatever `stdinEnabled` says, as Quickshell does.
