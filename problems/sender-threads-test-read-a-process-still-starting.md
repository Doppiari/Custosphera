# The test of the sender's threads read a process that was still starting

Author: [importriri](https://github.com/importriri).

Status: corrected in the test, software-verified on Arch Linux. The failure in
the nested lab printed only the name of the check, so the state it read there is
inferred.

## Symptom

`tests/hyperlabctl_contract.py` was red once in a full run in the nested lab,
after a change that touches nothing it reads:

```text
FAIL thread_line_logged
```

It had been red once before in the same way, and green when repeated.

## Cause

"Restart capture" records where each thread of the Looking Glass sender waits
before it stops it. The test runs that script on a `sleep` that stands in for the
sender, and requires one line with the name `sleep` and the state `S` or `R`.

It started the `sleep` and went on at once. `Popen` returns when the program has
been executed, not when it sleeps: it still has to read its own file and
libraries. With a busy disk it waits for them in state `D`, which the check
rightly does not take for a sleeping sender.

On Arch Linux, with another process writing to the disk, 23392 of 23716 new
`sleep` processes were seen in state `D` before they slept. A stand-in held in
that state makes the test fail with the same single line.

The script is not wrong: it records the state it finds.

## Correction

The test waits, for at most twenty seconds, until the stand-in has its name and
is asleep, and only then runs the script. What it requires of the line did not
change. A failure now prints the log it read.

## Regression proof

The stand-in is now a shell that becomes the `sleep` after half a second. Without
the wait the test reads that shell, and is red on any computer.

The mutations are in `tools/hyperlabctl/MUTATIONS.md`.
