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
   with a check-mode copy of every shell-code copy in the role: the shell
   tree, `product.yml` and every bridge it installs under
   `/usr/local/bin` (`features.json` stays out: it has its own live
   observer). It also covers every copy a later role makes of an
   executable the shell runs: today the status bridge
   `/usr/local/bin/privatestack-hyperlab`, which `host_desktop_sway`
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
  will install. A check-mode copy of exactly those copies can predict
  it; the contract keeps both lists equal.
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
the `always` tag, the `when` and the fatal refusal. It applies the role's
own prediction, preflight and copies, then the Sway role's status-bridge
copy, with real Ansible into a temporary tree, with the real busy-child
test reading a fixture control group that holds a real child: a stale
bridge (including the status bridge), QML file or `product.yml` is refused
with installed hashes unchanged, an unchanged apply passes while busy and
an idle shell receives the code. It also checks when the outdated record
is written, removed and refused. `tests/host_quickshell_runtime_contract.py`
checks unknown verbs (contract and offers identical to the answer without
them), malformed known verbs, and the notice in both panes. This is
software verification; the Nitro check remains open.
