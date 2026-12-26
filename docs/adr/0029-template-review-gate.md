# ADR 0029 - The Template review gate

Status: accepted. Implements the milestone 4 item "Template review gate". The
class table is read from the roadmap's Template tables, as amended below; the
operator may change it, and a change is a reviewed edit of one table.

## Context

A Template decides what its Machines may be: the networks they may live on,
whether they get the GPU and with which handoff class, whether they are
permanent or disposable, and whether Looking Glass presents them. Until now
nothing stopped a Template from offering a combination its purpose forbids:
a server with the GPU, or a gaming Template whose Machines could be created
both where the store accounts live and where modded games run. The factory
checked each Machine against its Template, and the ceiling rule
([ADR 0022](0022-network-trust-and-gpu-policy.md)) against its network, but
the Template itself was trusted.

## Decision

Every Template names a `class`, and one table in
`tools/hyperlabctl/hyperlabctl/machine_factory.py` (`TEMPLATE_CLASSES`) bounds
what each class may offer:

| Class | Networks | Devices | GPU profiles | Lifecycles | Looking Glass |
|---|---|---|---|---|---|
| server | clean, dev, dirty, services, lab | standard | none | both | no |
| workstation | clean, dev, dirty, services | standard, VFIO | any, under the ceiling | both | yes |
| gaming | exactly one of clean, dirty, lab | standard, VFIO | any, under the ceiling | both | yes |
| services | services | standard, VFIO | its own review | both | no |
| disposable | clean, dev, dirty, services, lab | standard | none | disposable only | no |

On top of the table, a Template that offers a ranked network (`clean`,
`dev`, `dirty` or `lab`) may not offer a GPU handoff profile above all of
them, even if it also offers `services`; which network and profile a
Machine gets is checked again when the Machine is made. The `services`
network has no rung, so the GPU profiles of a Template that offers only
`services` are its own review, as ADR 0022 records.

The factory applies the gate when it loads the catalogue, and fails the
catalogue closed on a Template outside its class, as for any invalid
Template. The repository's schema validator applies the same function, so a
Template outside its class cannot be committed with a green CI. A Template's
class must match its id (`server-`, `workstation-`, `gaming-`, `svc-`,
`browser-`).

## Consequences

- A gaming Template has one network: store accounts in `gaming-clean` never
  share a Template, and so never a Machine, with modded or offline games.
- Adding a class, or widening one, is one edit of the table, reviewed with
  the reason; the contract `tests/template_review_gate_contract.py` and the
  schema mutations fix what each class refuses today.
- The per-Machine checks stay: they are the second line behind the gate.

## Amendment (2026-12-21): a workstation on clean

Status of this amendment: accepted (operator decisions of 2026-12-19 and
2026-12-21).

A workstation Template may now offer the `clean` network as well as `dev`.
On 2026-12-19 the operator decided that Templates may go on every network
except written exceptions; on 2026-12-21, that a Machine for their own
accounts belongs on `clean`, so that those accounts are kept apart from the
other work.

- **Why `clean`, and nothing more.** The Machine that holds the operator's
  credentials lives where nothing untrusted runs. `dirty`, `services` and
  `lab` stay closed to workstations until a written network policy opens
  them. The amendment of 2026-12-19 below is that policy for `dirty` and
  `services`.
- **A Template that offers both.** The network of a Machine is chosen when it
  is made, so a Template on `dev, clean` does not by itself keep an account
  on `clean`. A Template meant for accounts offers `clean` alone.
- **What does not change.** The ceiling rule still bounds the GPU profiles
  by the networks a Template offers, and each Machine is still checked
  against its Template and its network when it is made. No other class
  changes, and no checked-in Template gains a network by this amendment.
- **The Context above.** Its example of "a workstation on the `clean`
  network" as a forbidden combination no longer applies and is no longer
  there. The other examples stand.
- **The written table.** `tests/template_review_gate_contract.py` compares
  the networks in the table above, and where it says "exactly one of", with
  `TEMPLATE_CLASSES`, class by class, so neither can be widened without the
  other.

## Amendment (2026-12-19): Template networks

The following amendment is accepted (operator decision of 2026-12-19).

A Template may be offered `clean`, `dev`, `dirty` and `services`, and only a
restriction with a written security reason stays. No reason was ever written
for the narrower network lists of the server, workstation and disposable
classes, so those three may now be offered all four networks. Server and
disposable Templates keep `lab`; the workstation class still has no `lab`.
The gaming and services classes keep their limits.

For the workstation class this goes further than the amendment of
2026-12-21 above, which kept `dirty` and `services` closed: they are open
now, and only `lab` stays closed. That amendment kept them closed "until a
written network policy opens them". The operator's general decision of
2026-12-19 is that policy, and it supersedes the limit although this
amendment was written after that one. The rest of that amendment stands. A
Template meant for the operator's accounts still offers `clean` alone.

The GPU ceiling used to be skipped for a Template that offers `services`,
which was harmless while only the services class could. It now also holds for
a Template that offers `services` next to a ranked network: a VFIO
workstation on `dev` and `services` may not offer the `clean` profile, which
a Machine on `services` would otherwise carry to the GPU.

The gate does not close every such pair. The ceiling is the highest ranked
network a Template offers, and `services` has no rung. A Template that
offers `clean` next to `services` may therefore offer the `clean` profile,
and a Machine of it on `services` may carry that profile: the check made
when a Machine is created compares only ranked networks. That pair is for the
review of the Template, as ADR 0022 records for services. No checked-in
Template offers it, and the contract accepts it on purpose, so a later
ranking of `services` has to change that case knowingly.

The class is the outer bound. Each Template still offers only the networks it
lists, and its image narrows that list: a network the image does not allow is
refused.
