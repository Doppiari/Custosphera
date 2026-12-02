# ADR 0075 - Shell launches run in their own scopes

Status: Proposed

## Context

[ADR 0061](0061-resident-desktop-updates.md) replaces the running shell
after an apply changes its code, and refuses while the shell has busy
children; [ADR 0074](0074-refuse-before-shell-code-changes.md) moved that
refusal before the first copy. Every Machine connection opened from the
shell (console, SSH, Looking Glass) and every application started from the
launcher was such a child: it ran in `hyperlab-quickshell.service`'s
control group, which systemd ends when the service restarts. Twice
(`ddb4bd9` on 2026-11-25, `2385e0b` on 2026-11-30) an unattended host
apply was refused because a Looking Glass window or an SSH terminal was
open, and an apply can be held for days while the operator works in a
Machine. The refusal is right; the processes simply did not need to be the
shell's.

## Decision

Proposed:

1. **Applications.** `privatestack-shell-actions app-launch ID` runs
   `gio launch ENTRY` through
   `/usr/bin/systemd-run --user --scope --quiet --collect
   --expand-environment=no --unit=hyperlab-app-ID-TOKEN.scope
   --description=... -- /usr/bin/gio launch ENTRY`, where TOKEN is eight
   random hex digits. Both `systemd-run` and `gio` must pass the bridge's
   ownership check, at the probe and again just before the exec. What `gio`
   spawns inherits the scope. An entry marked `DBusActivatable`, which the
   installed GLib (2.88) supports, is started by the session bus instead,
   and an application already running may only be asked to open a window:
   either way the application is outside the shell's control group, but
   not necessarily in the `hyperlab-app` scope.
2. **Connections.** After its usual checks, `privatestack-machine-actions
   VERB MACHINE` for `console`, `ssh` and `looking-glass` execs the same
   form with `--unit=hyperlab-conn-MACHINE-VERB-TOKEN.scope` and the
   resolved command (`hyperlabctl open VERB MACHINE`, with `hyperlabctl`
   found on `PATH` before the bridge answers, and `/usr/bin/systemd-run`
   held to the same ownership check as in the application bridge). Every
   value is one argument;
   expansion is off because systemd-run expands `${...}` in the command of
   a scope by default (`systemd-run(1)`, `--expand-environment`). The
   `accepted` line now carries `unit`. A name too long for a unit (255
   characters), an untrusted `systemd-run` or a client that is not
   installed is refused before
   acceptance. Lifecycle and other foreground verbs are unchanged.
3. **Rediscovery.** The unit name is the record: a Machine name character
   outside `[a-z0-9-]` is written as `_` and two lowercase hex digits per
   UTF-8 byte, so each name has one spelling, and the verb and token close
   the name. `privatestack-machine-actions connections` runs `systemctl
   --user list-units --plain --no-legend --no-pager 'hyperlab-conn-*.scope'`
   and answers `{"phase": "connections", "connections": [{unit, machine,
   verb}]}` for the active ones. A name it did not write (another
   spelling, an unknown verb, bad hex, a control character), a short line,
   a duplicated unit or a failed listing refuses the whole answer. Window
   titles are never read.
4. **Output.** A client must not depend on a pipe to a shell that can die.
   `hyperlabctl open console|ssh` sends its own output, and so the client's
   after the exec, to a private log replaced at each start, as `open
   looking-glass` already did
   ([the earlier problem](../../problems/looking-glass-client-output-was-lost.md)):
   `$XDG_STATE_HOME/hyperlab/<kind>-client-<Machine>.log` (`~/.local/state`
   when unset), 0600 in a 0700 directory, no symlink or FIFO followed; a
   console of an external domain whose name a file name cannot carry is
   named by a digest of it. The caller is told the path first, so the pane
   still shows it when the client fails. Until that point (SSH readiness,
   Looking Glass sender preparation) `hyperlabctl` keeps the pipes, and its
   refusals still reach the pane. The application bridge does the same
   with `application-<ID>.log` just before its exec.
5. **The shell.** `MachineActions.qml` remembers the unit each of its
   runners started. It asks for `connections` at start, again every five
   seconds until one answer is read, and then only while it holds a
   connection it did not start. A listed unit
   it did not start is adopted: the Machine pane shows it open, a second
   one of the same verb and Machine is refused, it counts towards the limit
   of six, and the shell records it as accepted. When the listing stops
   naming it, it is recorded as closed, once. A runner's own unit is never
   adopted, even from a listing read just before the runner ended; one
   adopted from a listing read before the runner's `accepted` line is
   handed back to the runner and still recorded as accepted once. The
   shell holds the listing to the unit name too: an entry whose verb or
   Machine is not the one its unit encodes, in the bridge's spelling,
   refuses the whole answer. A malformed or refused answer changes
   nothing: no closure is inferred from an answer that could not be read.
   The QML never names systemd.
6. **What does not change.** The refresh and the ADR 0074 preflight keep
   their busy-child rule: a scope is not part of the service's control
   group, so it is not inspected, and any child still inside it (an
   operation bridge in flight, a connection an older shell started before
   this decision) is refused as before, and the apply fails with the named
   refusal until it is gone.

Operation tracking already survives a restart: lifecycle work runs in
`hyperlab-operation-*` units and is read back from its records. Focus
provenance does too: `hyperlabctl open` registers the process that becomes
the client (PID and start time) before the exec, inside the scope, and the
resolver reads that registry, not the shell's process tree, so a restarted
shell names the Machine of a window it did not open.

## Ruled out

- A transient service instead of a scope: the client would lose the
  caller's environment (Wayland socket, session bus) and the shell its exit
  status and failure text.
- Machine and verb in the unit's description or in a file: a second
  authority that can disagree with the name.
- Sending the client's output to the journal through `systemd-cat`: one
  more process between the bridge and the client, and guest names and paths
  in a log other users in the journal groups may read.
- Redirecting every connection's output in the bridge, before
  `hyperlabctl` runs: SSH readiness and sender-preparation failures would
  no longer reach the pane.
- Polling the listing all the time: a shell that started every open
  connection sees each end from its own runner.
- Loosening the refresh's busy rule: a process in the service's group still
  dies with it.

## Consequences and evidence

An apply that changes shell code no longer waits for Looking Glass, a
console, an SSH terminal or an application opened from the shell: the
shell restarts and they keep running. A connection being prepared (the
bridge's checks, a second or two) is still the shell's child and still
makes the refresh wait, then refuse after ten seconds. A shell running code
older than this decision keeps its connections as children until it is
replaced once with none open.

Only the refresh is covered. It ends the shell with `SIGKILL`, so no QML
runs and the shell's process objects are never destroyed. A graceful stop
or restart of the shell, such as `systemctl --user restart
hyperlab-quickshell.service` by hand, may still end the clients its
runners track: a connection's client keeps the runner's process, through
`systemd-run --scope` and the exec, and a process object destroyed while
its process runs can kill that process by PID, whatever its scope. This
was not observed here; the Nitro check below does not use a manual
restart.

The shell can also die while `hyperlabctl open` is still preparing a
connection inside its scope: waiting for the guest's SSH, or preparing
the Looking Glass sender and the login of a Linux guest, which can take
about two minutes. That preparation writes nothing to the shell's pipes.
The one write left, the notice naming the log, fails on the dead pipe; the
failure is written to the log instead, and the client starts as usual. A
preparation that fails while no shell is listening loses its reason: the
restarted shell adopts the scope and records it closed, and the operator
opens it again.

`tests/shell_launch_scope_contract.py` checks the real bridges' argument
vectors for applications and for each connection verb with hostile Machine
names (`$HOME`, `${HOME}`, spaces, `%h`, `-x`, non-ASCII, 150 characters),
that every unit name is a valid systemd unit name and gives back its
Machine and verb, the refusals before acceptance, the listing and its
refusals, the application log (private, told to the caller, a symlink
refused), a stand-in client that keeps writing to its log after the process
holding its pipes is killed with `SIGKILL`, before the output is redirected
(the connection still being prepared) or after, the refresh rule with the
client still the shell's child by PID but in its own scope (not busy) and in
the shell's group (refused), and the shell offscreen: it asks for the
listing at start, keeps asking only while it holds an adopted connection,
and adopts, refuses a duplicate, counts the limit and records each closure
once, refuses a listed verb or Machine its unit does not encode, reads
every unit the real bridge names for the hostile names above, and records
a connection adopted just before its runner's `accepted` line as accepted
once. `tests/host_app_launch_contract.py`
checks the catalogue inside the scope; `tests/shell_reload_after_apply_contract.py`
still refuses every busy child of the shell's group. This is software
verification. That the bar still names the Machine of a window after a
restart is argued from the provenance registry above, not tested here.
Which scope a launched application finally sits in is not tested either.
Nitro: open Looking Glass on a Machine from the shell, run
the host apply, and see the shell restart while Looking Glass keeps running
and the bar still names the Machine.
