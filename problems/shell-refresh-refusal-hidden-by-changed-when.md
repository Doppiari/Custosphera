# Shell refresh refusal hidden by its changed_when

Status: corrected in source and software-verified. Installed Nitro apply
and Predator replay remain pending.

## Observation

The host apply at `ddb4bd9` failed in `host_desktop_common : Refresh the
running HyperLab shell`. Ansible's headline was:

```text
A 'changed_when' expression failed: The filter plugin
'ansible.builtin.from_json' failed: Expecting value: line 1 column 1 (char 0)
```

and the failed result said `"changed": true`. The real reason was only at
the end of `stderr`:

```text
RuntimeError: Shell refresh refused: shell child PIDs [2575350, 2575426,
2575565, 2576737, 2576813, 2576833] are not read-only observers.
```

A read-only `ps` of those PIDs showed two `foot` windows, each with its
`ssh`, one `virt-viewer` and one `looking-glass-client`. All were direct
children of `qs -c hyperlab` in `hyperlab-quickshell.service`: Machine
connections (console, SSH, Looking Glass) the operator had opened from the
shell and still had open.

## Cause

The refusal itself was correct. `privatestack-machine-actions` replaces
itself with the connection client, so every open connection is a child of
the shell and lives in its control group. Replacing the shell would have
killed all four connections. [ADR 0061](../docs/adr/0061-resident-desktop-updates.md)
keeps such children busy and refuses.

Two defects made the refusal hard to read:

1. All three refresh tasks used
   `changed_when: (result.stdout | from_json).changed`. A refusal exits 1
   with empty stdout, and Ansible evaluates `changed_when` before it
   reports the non-zero exit. The parse error replaced the refusal as the
   headline, and the result reported a change that never happened (the
   refusal resumes the untouched shell). The
   [incomplete-stop failure](shell-refresh-refused-on-first-incomplete-stop.md)
   at `971ab67` showed the same `from_json` error, which was left unfixed.
2. The refusal named bare PIDs. The operator could not tell from the apply
   output what to close.

## Fix and verification

The two `host_desktop_common` tasks (in the role and the final `v1-host.yml`
play) and the `host_desktop_sway` GTK task now use
`result.rc == 0 and (result.stdout | from_json).changed`. Jinja stops at the
false exit-status test, so a failed refresh fails on its exit status with
its own message and `changed: false`. A successful run still reports only
the script's answer.

`describe_children` in the refresh script names each busy child as
`PID name`, using the kernel command name from `/proc/PID/comm`. Arguments
are never shown. The process sets this name itself, so it keeps only
letters, digits and `._+-`, replaces every other character with `?`, is
capped at the kernel's 15 bytes, and shows `unreadable` when it cannot be
read. The refusal now reads, for the same state:

```text
Shell refresh refused: shell children [2575350 foot, 2575426 ssh,
2575565 virt-viewer, 2576737 foot, 2576813 looking-glass-c, 2576833 ssh]
are not read-only observers. Close the Machine connections and
applications opened from the shell, or let them finish, then reapply.
```

The busy decision, the wait and the pause are unchanged.

`tests/shell_reload_after_apply_contract.py` runs the injected refresh
failure through real Ansible with the `ansible.posix.json` callback. It
requires the failed result to be the shell task with `rc` 1,
`changed: false`, `changed_when_result: false` and the refusal as the last
`stderr` line. With the old expression this produces exactly the host's
result. The cgroup stage refuses connection-shaped children and requires
their names in the message, a hostile command name to be sanitized and
bounded, and an unreadable one to be marked. The real busy-child fixture
requires the named message from the paused inspection. Mutations V71-V78
in `tests/MUTATIONS.md` were each red and green after restoration.

These are software checks. The next host apply with a connection open
should fail with the named refusal and `changed: false`. The same apply
with every shell-opened connection and application closed should refresh
the shell.
