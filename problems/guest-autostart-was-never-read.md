# A Machine that libvirt would start by itself passed validation

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified. The same refusal against a real libvirt
is pending.

## Symptom

Found by reading the role beside the output of virsh, 2026-12-22. No Machine
was affected: every reference spec says `autostart: false`, and the autostart
directory on Nitro was empty.

- A Machine whose spec says `autostart: false` passed validation whatever
  libvirt was going to do with it at the next boot.
- A spec that says `autostart: true` would have been refused at the end of its
  own creation, right after the role enabled autostart.

## Cause

The role looked for `Autostart: yes` in the output of `virsh dominfo`. virsh
prints `yes` for a network, in `net-info`, but `enable` or `disable` for a
domain. The pattern never matched, so the fact was always false and the
comparison with the spec compared a constant.

Nothing separated "autostart is off" from "the line was not understood", so
the wrong word looked like a good answer. virsh also prints a second line,
`Autostart Once:`, for a mark that starts the domain at the next start of
libvirt only. The role did not read it.

## Correction

`roles/guest/tasks/inspect.yml` reads three facts: autostart is on, the
one-time mark is on, and the answer could be read at all.
`roles/guest/tasks/validate.yml` refuses, in this order:

1. an answer without `Autostart: enable` or `Autostart: disable`;
2. a domain with the one-time mark, whatever the spec says, because the role
   never sets it;
3. an autostart that differs from the spec.

The last two messages give the command that puts it right, on the system
connection. The role does not clear a mark by itself.

`tests/guest_autostart_contract.py` evaluates the role's own expressions,
conditions and message on answers in the form of virsh 12.7, on an Italian
one, on the old `yes` and on an empty one.
