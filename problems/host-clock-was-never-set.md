# The host ran about a minute late and nothing set its clock

Author: [importriri](https://github.com/importriri).

Status: both causes corrected in source and software-verified. After the first
correction the Nitro's clock was still not set, which showed the second cause.
The recheck on Nitro after the second correction is pending.

## Symptom

On 2026-12-15 the Nitro was about one minute behind two public HTTPS servers.
`timedatectl` said `System clock synchronized: no` and `NTP service:
inactive`. The Machines run their own time client, so host and guest logs of
the same event disagreed.

On 2026-12-24, with `systemd-timesyncd` enabled and active for two days, the
Nitro was 76.8 seconds behind three public time servers. They answered when
asked directly on UDP 123, but `timedatectl timesync-status` said `Packet
count: 0` and named no server: the client had never asked anyone.

## Root cause

Arch ships `systemd-timesyncd` with systemd and leaves it disabled. Neither
the installer nor any role enabled it and no other time client was installed,
so the host ran on its hardware clock alone.

## Second cause: an empty wired port meant offline

`systemd-timesyncd` asks only while `systemd-networkd` calls the computer
online, and networkd judges by the links it manages that are required for
that, which is the default. The installer gives it the wired ports only; the
Wi-Fi belongs to `iwd` and networkd does not count it. So on a laptop without
a cable the only link that counted was the empty port:
`/run/systemd/netif/state` said `OPER_STATE=routable` and
`ONLINE_STATE=offline`, and the client waited for a network it already had.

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

For the second cause, the installer's `20-wired.network` now says

```ini
[Link]
RequiredForOnline=no-carrier:routable
```

and on a computer already installed `roles/base` puts the same two lines in
`20-wired.network.d/50-custosphera-online.conf` and runs `networkctl reload`.
A computer without that wired file, or whose profile says that another client
owns the clock, gets nothing. The role then reads the links again and says so,
without failing, if networkd still calls a computer with a routable link
offline.

**Why not `RequiredForOnline=no`.** It cures the clock too: with no required
link networkd gives no online state, and the client goes by carrier and
address. But `systemd-networkd-wait-online`, which enabling networkd enables
as well, passes over a link that is not required and wants at least one that
is online. With no other managed link it can only run into its two-minute
timeout, also on a computer with its cable in. It runs whenever a unit asks
for `network-online.target`, and Arch's weekly `archlinux-keyring-wkd-sync`
timer, enabled by default and made up at the next start when it was missed,
does. The range says instead that a port without a cable is no reason to be
offline, and the port stays required. Measured with the programs of systemd
261.3 on links of a private network namespace:

| `RequiredForOnline=` | Cable | Online state | `wait-online` |
|---|---|---|---|
| not set | out, Wi-Fi on | offline: the client does not ask | until its timeout |
| `no` | out, Wi-Fi on | none: the client asks | until its timeout |
| `no` | in | none: the client asks | **until its timeout** |
| `no-carrier:routable` | out, Wi-Fi on | online: the client asks | until its timeout |
| `no-carrier:routable` | in | online: the client asks | under 0.1 s, as when not set |

Nothing new waits. Without a cable that wait already ended in its timeout,
in the background, and it still does: networkd leaves an empty port at
`configuring`, and `wait-online` waits for that whatever the setting. The
price of the range is that networkd also says online when there is no network
at all; the client then tries, fails to find a server and tries again.

**Why only a reload.** networkd reconfigures the links whose files changed and
no other, so the bridges of the Machines and the Wi-Fi are not touched. In the
same namespace the wired port kept its address through a reload, while
`networkctl reconfigure` removed the address and asked for it again.

## What a restart must show

On a laptop on Wi-Fi without a cable, within two minutes of the login:

```bash
timedatectl timesync-status   # a server, and a packet count above 0
timedatectl                   # System clock synchronized: yes
grep ONLINE_STATE /run/systemd/netif/state   # ONLINE_STATE=online
```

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
the base role reaches. For the second cause its fake `networkctl` reads the
network files itself and works out from them what is online: an empty wired
port before and after the apply, a second apply without a change, a refused
reload made good by the next apply, a networkd that does not answer, no wired
file, and a later file that requires the port again. The installer's own file
goes through the same reader, and `bootstrap/tests/unit.bats` reads the file
the installer writes. `tests/host_operation_lifecycle_contract.py` steps the
clock back an hour before an operation ends, however it ends.
`tests/host_operation_qml_contract.py` and the `clock-step` scenario of
`tests/host_quickshell_runtime_contract.py` do the same to the shell, and its
`fullscreen-frame` scenario to the keyboard record.
