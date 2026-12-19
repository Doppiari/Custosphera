# The border and keyboard service kept the code it had started with

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the focus accent self-update
contract. The check on Nitro is pending.

## Symptom

On 2026-12-17 a change to the keyboard rule in `tools/focus_accent.py`
reached the Nitro at 05:42. The keyboard went on behaving as before. The
user service `hyperlab-focus-accent.service` was still the process started
on 2026-12-15 at 17:27, and the new rule did nothing until the service was
restarted by hand.

## Root cause

The service is started once per session by a launcher that runs
`tools/focus_accent.py` from the checkout. Since the
[earlier record](focus-accent-kept-old-resolver.md) it loads the resolver,
`tools/surface_provenance.py`, again whenever that file changes. It did not
look at its own file, and nothing else did: the apply copies the unit and
the launcher but not this code, and the refresh of resident code after an
apply covers the shell and the Control Center only. So a running service
used the new resolver with its own old code until the next login.

## Fix

The service follows its own file. A file that changed and then stayed the
same for two seconds is compared by content with the code that is running.
New content is checked in a separate process with the file's `validate`
command; a file that does not load, or loads without reaching its entry
point, is named once in the journal and the running version goes on. A file
that passes is taken between two passes of the service's loop: a colour that
stands for the focused window leaves the keyboard, the service stops as it
does on `SIGTERM` and gives every border back, waits for its children, and
replaces its own process image with the new file. The PID stays, so
systemd supervises the same process. The new code starts from the receipts
on disk, as after any restart.

The apply gained no task: a restart from the apply would need root to act in
the operator's session and would not follow a checkout that changes without
an apply. The reasons and what follows from them are in the
[shell document](../docs/hyperlab-shell.md#the-border-and-keyboard-service-follows-the-checkout).

Two gaps of the first version of this handover were found in review and
reproduced with the real process. It gave back a Host grey but kept a
network's colour on the keyboard, so a new file that loaded and then failed
left that colour there while the focus moved on. And a `SIGTERM` during the
handover cut the cleanup short with a traceback: the signal handler raised
an interruption outside the block that expects it. Now every colour of the
focus goes first, and a stop during the handover is remembered: the cleanup
finishes and the process ends without starting the new file.

A service started before this change cannot follow its file: it needs one
restart or the next login.

## Regression proof

`tests/focus_accent_self_update_contract.py` starts the real service process
against a fake compositor adapter, trust watch and RGB broker, each of which
logs which process called it. It replaces the service's file and requires
the same PID to run the new file and answer the next focus change, every
border given back by the old process, unchanged receipts, the operator's
saved keyboard colours restored afterwards, and no child left unwaited. A
file that does not parse and one cut before its entry point must be refused
once each while the old process keeps answering; the same bytes written
again must change nothing. A file that loads and then fails must leave the
borders on the theme and the keyboard on the operator's colours, and a stop
sent during the handover must end the service cleanly. The breaks it catches are listed in
`tests/MUTATIONS.md`.
