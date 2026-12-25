# A stand-in's child outlived the timeout that killed the stand-in

Author: [importriri](https://github.com/importriri).

Status: corrected in the test, software-verified against a stand-in for that
`timeout`. A hosted run on Ubuntu 26.04 has not been observed with it.

## Symptom

CI failed at `d4ced4e` in `tests/desktop_report_contract.py`:

```text
Desktop report contract: the helper did not end within 45 seconds (shell deaf): ['grim', 'qs']
```

The same contract passes on Arch Linux.

## Cause

The report helper asks the shell its questions under
`timeout --kill-after=1 2`. The contract replaces the shell's client, `qs`,
with a Bash script. For a shell that ignores the request to stop, the script
was `trap '' TERM; sleep 60; exit 1`: two processes, the shell and `sleep`.

- GNU `timeout`, which Arch has, sends KILL to its whole process group, so
  both end.
- Ubuntu 26.04 has the `timeout` of uutils coreutils. Read in its published
  source (0.6.0 and 0.7.0, `send_signal_group` in
  `src/uucore/src/lib/features/process.rs`): before it signals the group, the
  program asks to ignore that signal itself. The kernel refuses this for KILL
  and the function returns there, so only the direct child is killed.

On the runner the script was killed and its `sleep` stayed, holding the pipe
that the helper reads the answer from. The helper waited for the end of that
pipe, 60 seconds away, and the contract gave up at 45.

The shell that merely never answers was not affected there: it ends on TERM,
which that `timeout` does send to the group, and the CI log leaves about six
seconds for everything before the deaf case. Its stand-in had the same flaw,
though. Under a `timeout` that signals only its child for TERM too, it lost
its whole 30 seconds and still passed, because 30 is less than 45.

The helper is right on both systems. The real `qs ipc call` is one process:
when it is killed, nothing is left to hold the pipe.

## Correction

The two stand-ins that never answer are now one process, like the client they
stand for: `exec sleep 60`. An ignored signal stays ignored through `exec`, so
the deaf one is still deaf. Both now last longer than the 45 seconds of the
contract. The contract's other stand-ins that run under `timeout` answer at
once, and the prompt, which waits while a line is typed, does not run under it.

The helper, its time limits and the 45 seconds did not change.

## Regression proof

`check_without_shell` runs the hung and the deaf shell twice: with the
installed `timeout`, and with one placed first in the fixture's `PATH` that
signals only the program it started, for TERM as for KILL. That one writes
down how each read ended, and the contract requires TERM for the hung shell,
KILL for the deaf one and an answer from the journal and from `git`. It also
requires that no process of those reads is alive when the helper has ended, so
a child that is too short to reach the 45 seconds is seen as well: with the
hung stand-in as it was, `sleep 30`, only this turns the case red.

- With the scripts as they were, that case fails here with the line CI
  printed, while the installed `timeout` passes.
- With the correction, one report costs the same under both, measured on Arch:
  4.1 and 4.2 seconds with the shell hung, 6.2 and 6.3 with it deaf.

The mutations are in `tests/MUTATIONS.md`.
