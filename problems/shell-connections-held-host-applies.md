# Open Machine connections held every host apply

Status: corrected in source and software-verified. Installed Nitro apply
and Predator replay remain pending.

## Observation

Twice an unattended host apply that changed shell code was refused: at
`ddb4bd9` on 2026-11-25 ([the earlier
write-up](shell-refresh-refusal-hidden-by-changed-when.md)) with two SSH
terminals, a console and a Looking Glass client open, and at `2385e0b` on
2026-11-30 with one Looking Glass client open for about ten hours. Each
time the refusal named the clients, correctly. Each time the apply could
only be repeated once the operator had closed them, which can be days
while work goes on inside a Machine.

## Cause

The refusal guards real work: restarting `hyperlab-quickshell.service`
ends every process in its control group, and the clients were in it.
`privatestack-machine-actions` replaced itself with the client, and
`privatestack-shell-actions app-launch` ran `gio launch`, whose application
inherits the caller's group. Nothing about a console, an SSH terminal, a
Looking Glass window or a launched application needs the shell once it is
open; they were in its group only because that is where a child starts.

A second, quieter dependency: the client kept the bridge's standard output
and error, pipes whose reader is the shell. Out of the shell's group, a
client would outlive the shell and then write to pipes with no reader, and
fail or be killed by `SIGPIPE`. Only Looking Glass already wrote to a file.

The same dependency had a narrower window, found in review: `hyperlabctl
open` prepares the connection inside the scope (SSH readiness, the Looking
Glass sender and a Linux guest's login, up to about two minutes) and only
then prints the notice naming the log and redirects. Python ignores
`SIGPIPE`, so a shell that died during the preparation turned that notice
into a `BrokenPipeError`, and a connection whose preparation had succeeded
never started. The restarted shell would adopt the scope and record it
closed, with nothing to say why.

## Fix and verification

[ADR 0075](../docs/adr/0075-shell-launches-in-their-own-scopes.md):
applications and connections run in transient user scopes of their own
(`systemd-run --user --scope`, expansion off), named so that a restarted
shell can list the open connections and read back their Machine and verb;
`hyperlabctl open console|ssh` sends the client's output to a private log
like `open looking-glass`, and the application bridge does the same before
its exec. `MachineActions.qml` adopts the connections an earlier shell
opened. The refresh and the ADR 0074 preflight are unchanged: what is still
in the shell's group is still refused.

A notice the dead pipe refuses is now written to the log instead, and the
redirect and the exec go on.

The shell holds each listed entry to its unit name: a verb or Machine the
unit does not encode refuses the listing. A connection a listing adopted
just before its runner's `accepted` line is handed back to the runner
without a second `accepted`. A graceful stop of the shell by hand is not
covered: only the refresh, which ends the shell with `SIGKILL`.

`tests/shell_launch_scope_contract.py` covers the argument vectors, the
unit names, the listing, a stand-in client that keeps running with its
output in its log after the process holding its pipes is killed, before
the redirect (still preparing) or after it, the refresh rule for a client
in its scope and in the shell's group, and the shell's listing poll and
adoption, offscreen. `tests/MUTATIONS.md` lists the mutations that turned
it red.

These are software checks. The next host apply that changes shell code
with a Looking Glass window open should restart the shell, keep the window
and keep the bar naming its Machine.
