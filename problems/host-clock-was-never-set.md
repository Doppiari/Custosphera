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
value is refused. `roles/base` runs before `hardware_probe`, so it first
selects the profile with that role's own checks: no match, two matches, or a
named profile whose devices are absent are refused before the clock is
touched. `kvm-host.yml`, which never probed the hardware, refuses such a
computer too now. The new flow is in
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
| **the shell's verification of an operation** | compared the record's date with the date of a reading | **broke, fixed here** |
| **age of what the shell shows** | wall clock | **broke, fixed here** |
| the accent service's keyboard record | dated on the wall clock and refused by the shell after 30 seconds | aged on the shell's own clock since 2026-12-23, before that reading reached `main` |

**Operation records.** A step back while an operation ran made its next
transition older than its creation. The record was refused, so the operation
never reached its end, and listing or starting any other operation was refused
too until the clock had caught up. A transition is now always later than the
one before it.

**Verification of an operation.** The shell called an operation completed when
a reading was dated after its end. After a step back, a reading from before
the end could be dated later and confirm it, and a fresh one was dated earlier
and could not, so the Machine stayed busy until the clock had caught up. The
shell now goes by the order in which it saw things: a reading counts when it
came after the end was seen, within a minute of elapsed time. A shell that
starts after the step and finds an end dated in the future cannot tell how old
it is and calls it unverified.

**Age of what the shell shows.** A step back made readings look younger: a
trust or GPU reading already marked stale became current again without a new
one, and a hung poll outlived its bound. The shell now measures ages and
bounds on a clock of its own that never goes back. It learns of a step the
next time it looks at the clock, at most 15 seconds later, so an age can read
short by that much. The time shown next to a reading is the corrected one.
After a step forward the shell may call its readings stale until the next
poll, at most 30 seconds.

**The keyboard record.** The accent service dates what it says about the
keyboard light, and the shell keeps the ring around a fullscreen guest once
that record is 30 seconds old. If the service had stopped, a step back would
have made its last record young again, and the ring would have gone on the
word of nobody. The shell now measures the age on its own clock, from the
first reading of each date. The start of a cue and the lock notice are
compared with the record's date, so they stay on the host's clock; after a
step back the ring may stay longer, by at most the step, until the service
writes a later date.

## Regression proof

`tests/host_clock_sync_contract.py` runs the role's own tasks with Ansible
over a fake `systemctl`: first apply, second apply without a change, check
mode with and without the unit, who owns the clock and which computers are
refused. Each fake host has its own copy of the two roles and its own
`group_vars/all/hardware.yml`, because `hardware_probe` accepts only the
profiles of the checkout it belongs to. It also asks Ansible which tasks a normal run of each playbook with
the base role reaches. `tests/host_operation_lifecycle_contract.py` steps the
clock back an hour before an operation ends, however it ends.
`tests/host_operation_qml_contract.py` and the `clock-step` scenario of
`tests/host_quickshell_runtime_contract.py` do the same to the shell, and its
`fullscreen-frame` scenario to the keyboard record.
