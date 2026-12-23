# A running provisioning read like a failed one, and a removed Machine as provisioned

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the provisioner and shell runtime
contracts; software-verified. Watching a real provisioning's card on Nitro is
pending.

## Symptom

Reproduced offscreen and in a scratch registry on 2026-12-18:

- While the first step of a provisioning copied the base image, the longest
  step of all, the Machine's card read "Provisioning incomplete: step 1 of 3
  (Create and start the domain)" in the warning colour. A provisioning that
  had failed at that step read exactly the same.
- A Machine whose domain had been removed, with its `finished` receipt still
  in place, read `state: not-created` and `Provisioned` in the same inventory
  row. Without a receipt it read "Not verified yet", and Verify needs the
  domain that is not there.
- Every row of the pane of a Machine without a domain was disabled with
  "machine is not uniquely present in live inventory".
- The resume command of a run stopped at step 2 or later did not say that the
  Machine must be running. This one was read in the code, not tried.

## Cause

- `provisioning_status` marks a live run with `running: true` and the suffix
  `, running now`. The card removed the suffix so that the line stays short
  and never looked at the flag.
- A receipt records what a run left behind. The reading took it for the
  present state, although the inventory row already knew that libvirt lists
  no such domain.
- The bridge answers capabilities only for a live domain, and refuses
  otherwise. The shell asked anyway and showed the refusal as the reason of
  every row.
- The inventory step reads the guest's address and host key through its
  agent, and no step after the first starts the domain.

## Correction

- With `running: true` the card reads "Provisioning: step N of M (label)" in
  the colour an operation in progress uses. The pane adds "running now" and
  **Open operation window**, and offers no command. A run started in a
  terminal has no such window, and the row says so. Without the flag the card
  shows the text as it came, in the warning colour.
- `without_domain` in `machine_provision.py` changes the words of a
  `not-created` inventory row only: "Not created: its domain is gone" for a
  `finished`, `verified` or `verification-failed` receipt, "Not created"
  without one. A failed check offers no next command there. The receipt
  and the reading's `receipt` field stay as they were. When the list of
  domains could not be read, nothing is called gone.
- The shell does not ask the bridge about a Machine the inventory reads as
  not created, and every operation says "Not created", or that the inventory
  is not current; the Connect header gives the same reason. The bridge refuses
  the same request as before.
- For a Machine that is shut off, Details read "Start NAME, then resume:"
  above a command that resumes at step 2 or later.

`hyperlabctl` keeps its sentence for a live run, "Provisioning incomplete:
step N of M (label), running now": a shell that is older than the checkout
knows only that form.

`tests/host_machine_provision_contract.py` renders the card and reads the
inventory of a scratch registry; the `machine-provisioning` and
`machine-not-created` scenarios of `tests/host_quickshell_runtime_contract.py`
drive the pane.
