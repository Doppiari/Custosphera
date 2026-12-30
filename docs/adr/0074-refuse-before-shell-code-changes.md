# ADR 0074 - Refuse a busy shell before its code changes

Status: Proposed

## Context

[ADR 0061](0061-resident-desktop-updates.md) replaces the running shell
after an apply installs new shell code, and refuses while the shell has
busy children: every Machine connection opened from the shell (console,
SSH, Looking Glass) is one. On 2026-11-30 the Nitro host apply of
`2385e0b` installed a machine-action bridge that answers two new verbs and
the QML that knows them, then refused the refresh because a Looking Glass
client was open. The refusal came after the copies, so the old shell kept
running against the new bridge. Its capability check rejected the whole
answer on the first verb name it did not know, and for fifteen hours every
Machine pane read "The machine bridge returned invalid capability data"
with Console, SSH, Looking Glass and every power action disabled
([the problem](../../problems/shell-refused-after-new-bridges.md)).

The refusal was right to keep the connections alive. It came too late to
prevent the skew it exists to prevent, and the shell had no words for it.

## Decision

Proposed:

1. **Refuse before the first change.** `host_desktop_common` starts, right
   after its validations and before any package, directory or file task,
   with a comparison of every shell-code copy in the role: the shell
   tree, `product.yml` and every bridge it installs under
   `/usr/local/bin` (`features.json` stays out: it has its own live
   observer). It also covers every copy a later role makes of an
   executable the shell runs: today the status bridge
   `/usr/local/bin/privatestack-hyperlab` and the theme controller
   `/usr/local/bin/privatestack-theme`, which `host_desktop_sway`
   installs. It writes nothing. When it reports a change, the refresh
   script's new `quickshell-preflight` surface runs as the desktop user
   with the same busy test, the same ten-second wait and the same
   refusal text as the refresh ("Shell refresh refused: shell children
   [...]"). A refusal stays fatal and reports nothing changed. An
   unchanged apply never inspects the shell, so an open connection does
   not block it. Check mode runs no preflight. Both tasks carry the
   `always` tag besides the copies' `hyperlab_provenance`: most bridge
   copies are untagged, so `--skip-tags hyperlab_provenance` must not skip
   the refusal while they still run. A tagged run predicts every bridge,
   so it may refuse for a bridge it would not copy.
2. **Forward-compatible capability answers.** `validCapabilityAnswer`
   skips a verb name it does not know: it is never stored, offered or
   shown. A known verb with a malformed entry, an answer for another
   Machine or another phase still refuses the whole answer, as before.
3. **Say when the shell is older.** When a refresh is refused and the
   checkpoint proves the running process is the exact resident it recorded
   (same boot, PID and start ticks) with another generation, the script
   writes `$XDG_RUNTIME_DIR/hyperlab-resident-quickshell-outdated.json`
   (mode 0600, created without following links, refused when redirected,
   hard-linked or public) before failing. A successful refresh removes it.
   The shell reads that file on its slow poll. The first reading is its
   baseline: a record that existed at start was written before this
   process loaded the installed code. A later, different, present reading
   (or an unreadable one) marks the shell older until it is replaced.
   Diagnostics and the Machine pane's Connect header then say "The shell is
   older than the installed desktop: close the Machine connections opened
   from the shell, then reapply" instead of the generic invalid-data
   message. A refusal the bridge reports keeps its own cause.

4. **Compare in one process.** The comparison was a check-mode
   `ansible.builtin.copy` until 2026-12-25. That starts several modules for
   each file: 120 seconds on the Nitro, in every pass, for files that one
   process reads in a twentieth of a second. It is now one call of the
   role's own module, `shell_code_plan`, with the whole list. The module
   reads the checkout and the installed files on the same computer, writes
   nothing in any mode and names the entries that differ. The refusal is as
   strict as before:
   - A file differs when its content, mode, owner or group differs, when it
     is missing, and when a link or anything but a regular file is in its
     place. A missing directory differs. Files that only the destination
     has do not count. These are the answers of the copy, and the contract
     asks the real copy the same questions.
   - The copy sets the mode and owner of an existing directory only when no
     file is below it, so only then does the module compare them. Any other
     answer would name a difference that no apply repairs, and refuse every
     apply while a connection is open.
   - Two answers are stricter. A link in place of a directory differs: the
     copy writes through it, but the refresh refuses such a tree. A
     directory in place of a file differs in every apply: the copy puts the
     file inside it once, then finds nothing to change, and the file the
     shell reads is still not there.
   - What cannot be read or compared stops the apply: an unreadable file on
     either side, a missing or redirected source, an empty list, a repeated
     destination. It is never an answer.

   The copy of the shell directory, 43 seconds with nothing to change, runs
   only when the module names that directory. The single-file copies always
   run.

   The accent service's contract lets a task that names the service only
   check, copy or link. Its list knew the prediction as a copy. It now also
   accepts the call of this module, and nothing beside it in the same task:
   the module only reads files and names what differs, and its own contract
   holds that it writes nothing.
5. **Removals are predicted too** (2026-12-30). The copy never deletes, so
   the files of a page that left the product need a task of their own, and
   taking them away changes the running shell's code as a copy does. The
   module's list `removed` names them, and one that is there counts as a
   change: the busy test runs also when nothing else differs, as after an
   apply that stopped between the copies and the removal. The removal takes
   only what the module answered. A directory, a link or anything else but
   a regular file under one of those names stops the apply before its first
   change, because Ansible's removal would delete a directory with
   everything in it. So does a link in place of the shell directory or of
   any directory above it, which would lead the removal somewhere else. A
   regular file under one of those names is taken to be the old one,
   whatever it holds.

The refresh after the copies is unchanged and still refuses a child that
appeared after the preflight. Item 3 reports that window, and a refusal by
the final refresh after the Hyprland role's service unit, only when the
running shell is the checkpoint's recorded resident.

Item 3 does not cover, and the shell then says nothing about its age:

- a refused refresh of a shell without that identity: the first apply
  after a login or a reboot, which recreate the runtime directory;
- an apply that fails after the copies for another reason (a failed
  assertion in this role, a failure in a later role) before any refresh
  ran: nothing writes the record.

In both cases the Machine pane shows the bridge's own failure text, as
before this decision. Item 1 makes the first case rare (a child must
appear between the preflight and the refresh); the second needs an apply
failure that is not a refusal.

## Ruled out

- Downgrading the refusal to a warning, or killing the children: the
  connections are the operator's work. ADR 0061 stands.
- Comparing the installed generation inside the preflight: before the
  copies it describes the code already installed, not what this apply
  will install. Comparing the sources of exactly those copies can predict
  it; the contract keeps both lists equal.
- One check-mode copy for each file with pipelining: 59 seconds against 63
  for the shell directory alone.
- Writing the outdated record at the preflight, before any copy: an apply
  that then fails before copying (a package or directory task) would
  leave a shell that runs the installed code saying it is older, a false
  claim that lasts until the next successful refresh.
- Ignoring malformed known verbs as well: a malformed answer for a verb
  this shell offers is a real bridge fault and must stay visible.
- Judging age from a process without a checkpoint identity: after a login
  or reboot nothing proves which code that process runs, so the shell
  makes no claim.
- A notice instead of the refresh: ADR 0061 already rules it out; the
  notice only names a state the refusal could not prevent.

## Consequences and evidence

A changing apply with a Machine connection open now fails before it
installs anything, and the running shell keeps working with the code and
bridges it was started with. The operator closes the connections and
reapplies, as before. A shell already older than the installed bridges
(the Nitro state that led here) does not contain the new QML and is
not helped until it is replaced once.

`tests/shell_reload_after_apply_contract.py` checks the order (nothing but
validations before the preflight), the prediction list against the role's
copies and every Sway or Hyprland copy of an executable the shell runs,
the `always` tag, the `when` of the preflight and of the directory copy,
and the fatal refusal. It applies the role's
own prediction, preflight and copies, then the Sway role's status-bridge
copy, with real Ansible into a temporary tree, with the real busy-child
test reading a fixture control group that holds a real child: a stale
bridge (including the status bridge), QML file or `product.yml` is refused
with installed hashes unchanged, for the full apply and for `--tags
hyperlab_provenance`. An idle shell receives the code; the next apply passes
while busy, changes nothing and skips the directory copy. The same contract
leaves only files of the removed page on an installed tree: a busy shell keeps
them, an idle one loses them and nothing else, and a directory under one of
their names stops the apply with its contents and every other file unchanged.
`tests/shell_code_plan_contract.py` compares the module with the real copy,
checks that it leaves the trees untouched, makes each read fail in turn and
counts the modules that the role's own list starts: one. The first contract
also checks when the outdated record
is written, removed and refused. `tests/host_quickshell_runtime_contract.py`
checks unknown verbs (contract and offers identical to the answer without
them), malformed known verbs, and the notice in both panes. This is
software verification; the Nitro check remains open.
