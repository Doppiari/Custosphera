# A refused shell refresh left new bridges under an old shell

Status: corrected in source and software-verified. Installed Nitro apply
and Predator replay remain pending.

## Observation

On 2026-11-30 at 03:23 the Nitro host apply of `2385e0b` installed a new
`/usr/local/bin/privatestack-machine-actions`, which now answers the verbs
`verify-existing` and `diagnostics`, and the new QML under
`/etc/xdg/quickshell/hyperlab`. "Refresh the running HyperLab shell" was
then refused, as [ADR 0061](../docs/adr/0061-resident-desktop-updates.md)
requires, because a Looking Glass client opened from the shell was its
child. The apply failed.

The shell started the day before kept running. From 03:23 to 18:09 every
Machine pane read "Unavailable: The machine bridge returned invalid
capability data", and Console, SSH, Looking Glass, Start, Shut down,
Reboot and Force stop were all disabled. To the operator the whole system
looked broken. The same refusal failed two unattended applies that day.

## Cause

Two defects met:

1. The refusal came after the copies. `host_desktop_common` installed the
   shell sources and every bridge first and checked for busy children only
   in its final refresh task. A refused refresh therefore left exactly the
   skew it exists to prevent: new bridges under an old shell.
2. `ShellState.validCapabilityAnswer` rejected the whole answer when it
   met one verb name it did not know. Any bridge that learns a verb before
   the shell is replaced disables every action, including the ones the
   shell knows.

The shell also had no words for its own age: the only text was the generic
invalid-data message.

## Fix and verification

[ADR 0074](../docs/adr/0074-refuse-before-shell-code-changes.md):

- the role now starts with a check-mode copy of all its shell-code copies,
  plus the status bridge the Sway role installs later, and, when that
  predicts a change, the refresh script's `quickshell-preflight` runs the
  same busy test and refuses with the same words before any file is
  copied; both tasks are tagged `always`;
- an unknown verb name is skipped (never offered, never shown), while a
  malformed known verb, another Machine or another phase still refuses the
  answer;
- a refused refresh of the exact resident the checkpoint recorded leaves a
  private record in the runtime directory. A shell that sees a new record
  after its start says in Diagnostics and the Machine pane that it is older
  than the installed desktop and how to fix it.

`tests/shell_reload_after_apply_contract.py` applies the role's own
prediction, preflight and copies with real Ansible into a temporary tree.
The real busy test reads a fixture control group that holds a real child.
A stale bridge (the machine-action or the Sway status bridge), QML file or
`product.yml` is refused with every installed hash unchanged.
`tests/host_quickshell_runtime_contract.py` feeds an answer with every
known verb plus an unknown one and requires the same adopted answer and
offers as without it. Mutations V79 to V91 in `tests/MUTATIONS.md` were
each red and green after restoration.

The notice is not universal: after a login or a reboot, or when an apply
fails after its copies for another reason, the shell says nothing about
its age (ADR 0074 lists these cases).

The running Nitro shell predates this code: it is fixed only once it has
been replaced. These are software checks. On the Nitro, an apply that
changes a QML file while a Looking Glass window opened from the shell is
open must refuse before copying, leave the installed hashes unchanged and
leave every Machine action usable.
