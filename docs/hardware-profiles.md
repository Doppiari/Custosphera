# Physical host profiles and compatibility evidence

`host_profile` selects the physical laptop. It is intentionally different
from a VM `device_profile` (`standard` or `vfio`): one answers *which machine
is running Ansible*, the other answers *which virtual hardware a guest gets*.
Reusing one key for both would let a VM spec overwrite laptop selection.

The public pipeline does not ask users to edit a raw `vfio-pci.ids=` string.
`hardware_probe` reads numeric PCI identities, selects one complete reviewed
host profile, and refuses an absent or ambiguous automatic match. An explicit
unknown profile keeps its own error and is never masked as unknown hardware.

Known component profiles:

- `nitro-3060`: `10de:2520` + `10de:228e`
- `predator-3070`: `10de:249d` + `10de:228b`

Run `ansible-playbook -K playbooks/preflight.yml` first. The local report records,
without DMI serial numbers:

- selected `host_profile` and label;
- ordered VFIO ID-to-PCI-address records;
- GPU and GPU-audio PCI addresses;
- detected CPU thread count;
- the CPU threads that share a core, one list for each core (`cpu_cores`), as
  the kernel gives them;
- the complete detected numeric PCI-ID set.

How a kernel numbers the threads of a core differs between computers: six
cores may be `0,6 1,7 ...` or `0,1 2,3 ...`. The lists are therefore read from
`/sys/devices/system/cpu/cpu*/topology/thread_siblings_list`, which any account
can read, in a check mode run too, and written as
`cpu_cores: [[0, 4], [1, 5], [2, 6], [3, 7]]`. They are recorded only when every
thread has its own list, appears in one list only, and the threads are as many
as the detected count. Otherwise the report says `cpu_cores: null` and the run
says why: the lists are never guessed, and the profile is selected without
them. The [plans by core](#cpu-plans-by-core) of the Predator are built from
this line; the reviewed plans of the Nitro do not read it.

The public profile leaves evidence fields null until a real report is reviewed;
addresses are collected, never guessed. A new laptop is added only after that
report and the validation checklist in `arch-hypervisor-lab/hardware/` have
been reviewed. Component-level success is not called a full pipeline pass.

## Caps Lock as Super on the Predator

The Super key of the Predator does not work, and every shortcut of the host
starts with it. Its profile therefore carries the XKB option `caps:super`:
under Hyprland and Sway, Caps Lock is a second Super key and no longer toggles
capitals. The lock screen and the header of the key sheet say so on that
computer. The boundary is unchanged: `SUPER` is the host's modifier and `ALT`
the guests' ([keybinding security](keybinding-security.md)). The other profiles
set no option, and a computer without a recorded profile gets none.

## The laboratory role (proposed)

[ADR 0082](adr/0082-laboratory-host-reached-from-the-first-host.md) proposes
one more thing a profile may say: that the laptop may be a laboratory host, a
second computer that accepts SSH from the operator's first host so that
published platform code is checked there. None of it is built:
`hardware.yml` has no such key and no host listens for SSH.

As proposed, the key is `laboratory_host: true`. It is absent by default and
refused with any other value. It is proposed for `predator-3070` and never
appears in `nitro-3060`: the daily host does not listen. The key permits and
opens nothing by itself. The operator opens the door at that laptop's
keyboard, and the first host's address is a local value that is never in this
repository.

What a laptop gives up with the role: a computer that accepts SSH is no
longer one that nothing reaches from outside; everything on it then depends
on the SSH server having no flaw and on a key kept on another computer.

## Nitro VFIO CPU isolation

The reviewed i5-10300H topology has four physical cores with sibling pairs
`0/4`, `1/5`, `2/6` and `3/7`. VFIO rendering selects a plan by the guest vCPU
count and refuses it unless preflight still reports eight host threads.

The four-vCPU plan gives complete sibling pairs `2/6` and `3/7` to the guest,
keeps `0/4` for QEMU emulation and the host control plane, and assigns `1/5` to
the disk I/O thread. This is the preferred interactive Linux workstation plan.

The six-vCPU plan gives `1/5`, `2/6` and `3/7` to the guest while QEMU emulation
and I/O share `0/4`. It exists for reviewed Windows benchmark workloads; it is
not the default for `arch-dev` because the host-side display client still needs
predictable CPU time.

Both plans render `host-passthrough`, explicit libvirt vCPU pins, emulator and
I/O-thread pins, a matching virtual topology and one disk I/O thread. PCI
addresses remain host-local evidence and are never copied into public profiles.

## CPU plans by core

Thread numbers can be written in a profile only for a computer on which
somebody has read them. The Predator has six cores of two threads, and how its
kernel pairs them is not known here, so its profile writes no number:

```yaml
cpu_pinning:
  host_cpu_threads: 12
  plans: by-core
```

VFIO rendering then builds the plans from `cpu_cores` in the report of
`playbooks/preflight.yml`, with the rule `hyperlabctl doctor --hardware
--profile` proposes plans with
([ADR 0050](adr/0050-hardware-readiness-and-profile.md)): the first core keeps
QEMU emulation and the host control plane, the second takes the disk I/O
thread while one is free, the guest takes whole cores from the last one down,
and one whole core always stays with the host. Run on the Nitro's four pairs,
the rule gives exactly the two reviewed plans above.

| `cpu_cores` in the report | 4 vCPUs | Emulation | Disk I/O |
| --- | --- | --- | --- |
| `[[0, 6], [1, 7], [2, 8], [3, 9], [4, 10], [5, 11]]` | `4/10`, `5/11` | `0/6` | `1/7` |
| `[[0, 1], [2, 3], [4, 5], [6, 7], [8, 9], [10, 11]]` | `8/9`, `10/11` | `0/1` | `2/3` |

Six cores of two threads give plans for 2, 4, 6, 8 and 10 vCPUs; with 10,
emulation and disk I/O share the first core. Every check made on written plans
is made on these too.

Nothing is completed by a guess. A GPU Machine is refused, with the reason,
when:

- the report has no `cpu_cores` line, or says `cpu_cores: null`: the sentence
  says to run `playbooks/preflight.yml` and look at its report;
- the lists do not hold each of the twelve threads exactly once, or the report
  counts another number of threads;
- the cores are not all of one size, as on a CPU with cores of different
  kinds;
- the lists are not written as preflight writes them, the threads of a core
  ascending and the cores by their first thread;
- the Machine asks for a number of vCPUs that has no plan: the sentence names
  the numbers that have one.

A profile with written plans never reads `cpu_cores`: the Nitro answers as
before, whatever its report says of the cores. Plans by core pass the
automated tests; no GPU Machine has started with one on the Predator yet.
