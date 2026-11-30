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
