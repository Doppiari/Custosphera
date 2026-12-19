# The host ran about a minute late and nothing set its clock

Author: [importriri](https://github.com/importriri).

Status: corrected in source and software-verified. The recheck on Nitro after
a restart is pending.

## Symptom

On 2026-12-15 the Nitro was about one minute behind two public HTTPS servers.
`timedatectl` said `System clock synchronized: no` and `NTP service:
inactive`. The Machines run their own time client, so host and guest logs of
the same event disagreed.

## Root cause

Arch ships `systemd-timesyncd` with systemd and leaves it disabled. Neither
the installer nor any role enabled it and no other time client was installed,
so the host ran on its hardware clock alone.

## Fix

`roles/base` enables and starts `systemd-timesyncd`. It writes no
configuration, so the distribution's server pool stays. A host profile with
`time_client: other` keeps the role away from the clock; any other unknown
value, or two matching profiles that disagree, is refused. `roles/base` runs
before `hardware_probe` selects the profile, so it finds the profile itself,
by the same PCI identities. The new flow is in
[`network-flows.md`](../docs/network-flows.md#the-host-to-the-internet).

## What a correction touches

`systemd-timesyncd` steps the clock for a large error, forwards or backwards,
as soon as the network answers. On Wi-Fi that can be after the login. Every
place that keeps or compares a time was read for this change:

| What | How it uses time | A step |
|---|---|---|
| GPU ladder | none: it lives until the host restarts | harmless |
| shell and recovery refresh checkpoints, keyboard baseline | kernel boot ID and, for the checkpoints, ticks since boot | harmless |
| focus answers, accent service, VM transaction deadlines | monotonic clock | harmless |
| image, service backup, Windows workshop and reservation receipts | digests and identities | harmless |
| provisioning receipts, Machine and Workbench records, emergency stop record | a date that is checked for its form or shown, never compared with now | the date may be off by the error |
| libvirt network leases | dnsmasq keeps an expiry date | a lease ends early or late by the step; reserved addresses stay |
| hourly integrity check | systemd calendar timer | systemd computes it again when the clock changes |
| Hyprland watch heartbeat | wall clock, bounded after a step back | at most one heartbeat late |
| **Machine operation records** | a transition may not be older than the operation | **broke, fixed here** |
| age of what the shell shows | wall clock | see below |

**Operation records.** A step back while an operation ran made its next
transition older than its creation. The record was refused, so the operation
never reached its end, and listing or starting any other operation was refused
too until the clock had caught up. A transition is now always later than the
one before it.

**Age of what the shell shows.** After a step forward the shell may call its
readings stale until the next poll, at most 30 seconds. After a step back, a
source that stops answering at that very moment reads as current for longer,
by the size of the step, and the result of an operation that ended just before
it can wait as "verifying" for as long. Neither shows a state that was not
read from the host. This is left as it is: it needs a step back and a failing
source together, and the next successful poll ends it.

## Regression proof

`tests/host_clock_sync_contract.py` runs the role's own tasks with Ansible
over a fake `systemctl`: first apply, second apply without a change, check
mode with and without the unit, and who owns the clock.
`tests/host_operation_lifecycle_contract.py` steps the clock back an hour
during an operation.
