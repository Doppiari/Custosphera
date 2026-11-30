# Every existing Machine showed a provisioning warning with a home path

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the provisioner, operation and
shell runtime contracts; software-verified. Verifying `dev-01` and
`srv-tz-01` from the pane on Nitro is pending.

## Symptom

On 2026-11-25, after provisioning receipts were introduced, all six product
Machines on the Nitro (`dev-01`, `riri`, `sid`, `srv-01`, `srv-tz-01`, `nd`)
read "Provisioning unknown" in the warning colour. Each card also printed,
wrapped over three lines, the command that would provision it again:
`cd <the operator's checkout under /home> && privatestack-machine-provision
NAME`. It filled the card, repeated on every card and put a personal path on
screen.

## Cause

Two things, both in the reading of a receipt:

- The only receipt that could read as known was `finished`, written by a
  whole provisioning run. A Machine provisioned before receipts existed had
  none, and `--from` refuses without one, so the only way out was running
  the whole provisioning again on a Machine that worked. After
  `close-access` the profile passes need the account's password, so even
  that failed on a workstation; a server had no other way at all.
- `provisioning_status` built the resume command with the absolute
  checkout (`cd /home/... && ...`), and the card printed it verbatim.

## Correction

- `hyperlabctl machine verify-existing NAME`, also the pane's **Verify
  provisioning** through the reviewed operation path, runs only the
  read-only checks a run ends with and writes a `verified` receipt when all
  pass, or `verification-failed` at the first red check. It never writes
  `finished` and never changes the guest: the agent check reads `guest-info`
  first. Blocking `guest-exec` alone can leave other calls such as
  `guest-file-write` enabled. The verifier compares all enabled calls with
  the role's allow-list before probing the explicitly disabled `guest-exec`.
- Verification uses strict domain comparison because the general validator
  can accept a legacy duplex codec for migration. It checks the resolved
  SSH identity and pin settings before connecting. A server's sudo exception
  requires a confirmed locked or passwordless account. Looking Glass
  connection setup alone cannot establish that capture started.
- The reading carries a checkout-relative command. The card shows one line
  and no command; the pane's Details show the command, with the checkout
  written as `<checkout>`.

`tests/host_machine_provision_contract.py` verifies receiptless servers and
workstations with every check green and with each check red (open
passwordless sudo, a sender waiting for source selection, an agent that
lists `guest-exec` as enabled) and renders the card offscreen.
