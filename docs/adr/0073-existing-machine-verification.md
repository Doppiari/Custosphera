# ADR 0073 - Verify provisioning on an existing Machine

Status: Proposed

## Context

ADR 0017 (amendment of 2026-11-25) records each provisioning run in a
receipt, and only a `finished` receipt reads as provisioned. Every Machine
provisioned before receipts existed has none and reads "Provisioning
unknown" for good: `--from` refuses without a receipt, and a whole run again
fails on a workstation once `close-access` has run (the profile passes then
need the account's password). A server has no way out at all. The card also
printed the resume command with the operator's absolute checkout path
([the problem](../../problems/legacy-machine-provisioning-unknown.md)).

## Decision

`hyperlabctl machine verify-existing ID` verifies a Machine without a
receipt by running only the read-only checks a provisioning run ends with,
in order, stopping at the first that fails:

1. `domain`: the generated spec is exactly the record's projection and
   `playbooks/vm-validate.yml` requires strict XML equality, including playback-only audio;
2. `inventory`: the strict host-side inventory publishes again;
3. `ssh`: SSH answers with the published, strictly checked host key;
4. `agent`: the enabled calls in `guest-info` match the full close-access
   allow-list, and `guest-exec` appears exactly once as disabled. Only then
   does the verifier probe `guest-exec` and require its specific refusal.
   The provisioner contract compares the enabled set against the role defaults;
5. `sudo`: workstations require `sudo -n true` to ask for a password.
   Servers read their account status with `passwd -S` over the pinned channel.
   A locked or passwordless account may retain passwordless sudo. A usable
   password requires sudo refusal, and an unknown status fails verification;
6. `capture` (VFIO with Linux Looking Glass): the sender's health reports
   Capture Start or resumed frames in the current capture. The sender is observed, never restarted.

It holds the provisioner's per-Machine lock and writes the receipt through
the same private directory, atomically, bound to the record's SHA-256, with
its own check ids and two terminal states: `verified` when every check this
record calls for passed, read as "Provisioning verified DATE", and
`verification-failed` at the first red check, read as "Provisioning
incomplete: step N of M (label)". It never writes `finished`. Only a missing
receipt or a `verification-failed` one may be replaced; a run's own receipt
keeps its evidence and its `--from`, and a `verified` one stays until a run
replaces it.

The pane offers **Verify provisioning** as one reviewed action,
`machine.verify-existing`, through the existing operation path: the runner
accepts exactly `[hyperlabctl, machine, verify-existing, ID]`, for the
Machine's own generated spec, and the operation window takes the become
password `vm-validate.yml` asks for. The shell settles the operation only
on a fresh inventory reading that shows the `verified` receipt.

The Machines card shows one line (`Provisioning unknown`, `Provisioning
incomplete: step N of M (label)`, `Not created`, or nothing when finished
or verified) and no command. The reading carries a checkout-relative
command; the pane's Details show it, with the provisioner's checkout
written as `<checkout>`, and `machine show` returns it.

For an absent domain, the state chip already reads `Not created`. Details
preserve the receipt history and give the next creation command according
to the projection and lock. The old tile contract put that command in the
visible and accessible card text, exposing a personal checkout path.

## Ruled out

Writing `finished` would claim a provisioning run that nobody observed.
Accepting `--from` without a run receipt would skip steps with no proof of
completion. Adopting a Machine by declaration would leave its access controls
untested. Re-verifying a `verified` receipt would overwrite the dated evidence
that established its status.

## Consequences

A verification records what was true at the time of the check, not what
a run did: the receipt says `verified`, never `finished`, and a later run
replaces it. A Machine that fails `close-access` (open passwordless sudo on
a workstation or a password-bearing server, an agent whose enabled calls differ from the reviewed list) never reads verified.
The domain check needs the become password, so verification is a
privileged, non-destructive operation. Whether the checks are enough on
real hardware is the operator's verification of `dev-01` and `srv-tz-01` on
Nitro.

## Amendment (2026-12-09): one Verify action, set up by hand, close access next

The following amendment is proposed.

Machines finished by hand (`sid`, `riri` on Nitro) kept reading "Provisioning
unknown" on every card, and nothing said what would change it: Verify
needed close-access on the guest and the administrator password, and a red
check left a bare failure.

- **Wording.** A product Machine with no receipt reads `Not verified yet`
  on its card and in Details, with one **Verify** action in the pane. The
  pane says what Verify checks (the reading carries the labels of this
  record's checks), that it records the earlier steps as set up by hand, and
  that it asks for the administrator password. An unreadable, linked or
  foreign receipt, which Verify cannot replace, still reads `Provisioning
  unknown`.
- **Asserted earlier steps.** `hyperlabctl machine verify-existing NAME
  --asserted-earlier-steps` runs the same checks. Only when every check
  passes does its `verified` receipt also list the run's earlier steps
  (every step of the record's plan except a workstation's own `verify`),
  first and in plan order, with the result `operator-asserted` and no exit
  status. A failed check writes the plain `verification-failed` receipt and
  records no assertion. A reader accepts an asserted step only in a
  `verified` receipt, only before every observed check, and only when they
  are exactly the plan's earlier steps; anywhere else the receipt is
  unreadable. The reading adds `asserted: true` and reads `Verified · set up
  by hand`, on the card too, never `Provisioned`. The pane's Verify runs this
  form; the runner accepts exactly `[hyperlabctl, machine, verify-existing,
  NAME, --asserted-earlier-steps]`. Without the flag the command keeps the
  earlier behaviour.
- **Access found open.** The agent check reads the agent as open when
  `guest-info` lists `guest-exec` as enabled; the sudo check when `sudo -n
  true` runs and `passwd -S` reports a usable password. Either fails the
  check with one fixed sentence, and the reading of that receipt names
  `close-access` as `next`, with the command `hyperlabctl machine
  close-access NAME`. Any other mismatch (an extra enabled call, an account
  with no password) stays a plain failure: close-access would not explain or
  fix it.
- **Close access.** `hyperlabctl machine close-access NAME` holds the
  per-Machine lock, refuses unless the reading of this record says
  `next: close-access`, requires the generated spec to be the record's
  projection and the playbook to be in place, publishes the strict runtime
  inventory and runs exactly the provisioner's `close-access` step. It
  records nothing; the next Verify observes the result. The pane offers it
  as **Close access** behind the shared confirmation, and the runner accepts
  exactly `[hyperlabctl, machine, close-access, NAME]`. Its success settles
  as unverified until a verification reads it.
- **Start and Looking Glass warn, never refuse.** On a product Machine whose
  provisioning is neither finished nor verified, their rows say `not
  verified yet` and stay available as the bridge answers.

Ruled out: asserting without a passing verification (the assertion would
claim steps whose end state nobody observed); a `finished` receipt from an
assertion (it would read as a factory run); offering close-access for every
red agent or sudo check (it changes the guest, and only open access is what
it is for); refusing Start or Looking Glass on an unverified Machine (it
would lock the operator out of Machines that work).

Consequences: an asserted receipt is an operator's statement about the past
plus an observation of the present, and the shell says so. The difference
from a factory run stays visible for as long as the receipt stands. Whether
the wording and the close-access path hold on real hardware is the
operator's check of `sid` on Nitro.

Since 2026-12-27 the shell has its own words for these readings, and
`hyperlabctl` keeps the ones written above. The card and Details read
`Setup not checked`, `Setup checked · done by hand` and `Setup unknown`; the
rows of Start and Looking Glass say `setup not checked` for a missing
receipt, `setup not complete` for a run or a check that did not pass, and
`setup unknown` for evidence that cannot be read; and the pane and the card
name the check `Domain matches spec` "Machine matches its definition". "Not
verified" is left to a window whose owner is unknown
([the shell's Machine pane](../hyperlab-shell.md)).
