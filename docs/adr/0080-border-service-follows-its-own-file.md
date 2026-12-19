# ADR 0080 - The border service follows its own file

Status: Proposed

## Context

`hyperlab-focus-accent.service` colours the window borders and the
keyboard from the provenance resolver. Its launcher runs
`tools/focus_accent.py` from the checkout named in
`/etc/hyperlabctl/checkout`; the apply installs the unit and the launcher,
never that file. The service loads the resolver again whenever its file
changes, but kept its own code for the whole session: on 2026-12-17 a new
keyboard rule, pulled and applied, did nothing until the service was
restarted by hand
([record](../../problems/focus-accent-kept-its-own-code.md)). The operator's
request of 2026-12-15 is that the platform is the same after updates and
restarts, without a new login and without the operator.

[ADR 0061](0061-resident-desktop-updates.md) already refreshes resident
presentation from the apply: the shell and the Control Center are replaced,
inside the operator's session, when the apply changes the copies it
installed. Its freshness covers the checkout pointer and the resolver, not
this service.

## Decision

Proposed:

1. **The service replaces itself.** Its loop compares its own file's inode,
   dates and size with the last ones seen. A file that changed and then
   stayed the same for two seconds is read; other bytes than the running
   ones are checked by the file's own `validate` command in a process of
   their own (exit 0 and `FOCUS_ACCENT=PASS`), and must read the same after
   the check.
2. **Only from the host's checkout.** The first line of
   `/etc/hyperlabctl/checkout` must still name the checkout the service was
   started from. A missing or unreadable pointer, or one naming another
   checkout, refuses the file.
3. **A refusal keeps the running code.** It is said once per file and
   reason in the journal (`code-update-refused`) and checked again every
   minute: what the file reads can be repaired without the file changing.
4. **The handover is a normal stop and an exec.** Between two passes of the
   loop: `code-update` in the journal, in focus-trust the keyboard given
   back to the operator's colours, every border given back to the theme,
   the watchers waited for, then the same PID execs the new file as the
   launcher starts it, with `--handed-over <sha256>`. The new code starts
   from the receipts on disk, as after any restart. A stop that arrives
   meanwhile lets the cleanup finish and ends the process without the exec.
5. **The apply has no task for the service.** It copies the unit and the
   launcher; a second apply reports no change.
6. **Adapter verbs keep the old form for one generation.** Between a pull
   and its apply the service runs pulled code against the installed
   compositor adapter, so a change to a verb that either side uses keeps
   the form the other side knows for one generation, in both directions.

## Ruled out

- **The apply restarts the service, as ADR 0061 does for the shell.** The
  file changes with the checkout, not with the apply; a refresh from the
  apply comes before the pull or long after it, while the resolver from the
  same checkout already moves at the pull. It would be a second
  session-crossing path with its own checkpoint and refusals, one more way
  for a host apply to fail, and one the nested lab cannot run, since it has
  no graphical session.
- **A systemd path unit that restarts the service when the file changes.**
  It restarts on every write, a half-written or broken file included, with
  nothing that checks the new file or keeps the running code.
- **Keeping the colours on screen across the exec.** A colour would be
  shown by a process that has not proven it, and would stay for as long as
  the new file fails. Every update instead shows the theme's borders and, in
  focus-trust, the operator's keyboard for a moment. The system-trust colour
  is the host's own claim, follows no focus, and stays.
- **A stronger check that asks the installed adapter, `hyperlabctl` and the
  RGB broker whether they serve the new file.** The only interface an older
  running service shares with a newer file is `validate`; the stronger
  check needs a probe verb on the adapter first. Left open.

## Consequences and evidence

After this decision is installed, an update reaches the borders and the
keyboard within seconds of the pull; the operator restarts the service once,
because a process started earlier does not look at its file. A file that
does not load, or one in a checkout the host no longer names, changes
nothing on screen. A file that loads and then fails while running ends the
process: the unit's `Restart=on-failure` starts the same file again, and the
borders carry no trust colour until a file that runs is in the checkout. In
focus-trust the keyboard has the operator's colours, unless the RGB broker
did not accept that write within a second or the file failed after it had
coloured the keyboard itself: then the last colour stays. In system-trust
the colour of the host's claim stays as it was. Rule 6 is enforced by no
check; the one verb that gained an argument since, `focus-accent-set`
([ADR 0077](0077-every-window-wears-its-network.md)), has a check of its own.

`tests/focus_accent_self_update_contract.py` runs the real service process
over a fake compositor adapter, trust watch and RGB broker, replaces its file
and checks each point above, with the mutations catalogued in
`tests/MUTATIONS.md`. This is software verification; the Nitro check in
`docs/roadmap.md` section 11 is open.
