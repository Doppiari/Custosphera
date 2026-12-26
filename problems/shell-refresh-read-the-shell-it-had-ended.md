# Shell refresh read the shell it had just ended

Status: corrected in source and software-verified. The next host apply that
changes the shell is the first real evidence.

## Observation

The host apply at `33d0c87` failed in `host_desktop_common : Refresh the
running HyperLab shell`, after every copy had succeeded:

```text
File "refresh.py", line 542, in replace_shell
    if (new_pid, process_ticks(new_pid)) != (pid, started):
FileNotFoundError: [Errno 2] No such file or directory: '/proc/2240744'
```

The old shell had already been killed at that point. Its replacement was
systemd's to start one second later.

## Cause

The refresh ends the old shell with `SIGKILL` and then asks systemd every
100 ms which process the service has. The kill and systemd's own record of
it are not one step: until systemd has handled the exit, `systemctl show`
can still answer `active` with the old `MainPID`. The refresh handled that
answer while the old process still had its `/proc` directory, because its
start ticks were unchanged. It did not handle systemd reaping the process
between the answer and the read of its start ticks. The missing directory
was then an unhandled error, although it is what a normal restart does.

The failed PID is much lower than the PIDs of the apply itself, as the PID
of a shell that had been running for a long time would be. The log does not
name the old PID, so this is an inference; a real process that is killed
and reaped between the two reads gives the same traceback.

The error path had the same weakness. When the new shell never came back,
the refresh tried to tell the old shell that it was outdated, read the same
missing process, and reported that instead of `Shell did not restart with a
new resident identity`.

## Fix and verification

A process that has exited is not the new shell, so `replace_shell` asks
systemd again, within the same 30 seconds. Only the two errors that mean an
exited process are treated so: a missing `/proc` entry and `ESRCH`. A
foreign, redirected or malformed process is still refused at once. A
resident that has already gone is no longer told that it is outdated, and
the refusal itself is what the apply reports.

`tests/shell_reload_after_apply_contract.py` kills and reaps a real process
between the two reads, and checks both errors, the 30-second bound, the
immediate refusals and the reported refusal. It was red with the traceback
above before the fix. Mutations V111-V116 in `tests/MUTATIONS.md` were each
red, and green after restoration.
