# The end of an installation could be reported before its last events

Found on 2026-12-22, when the installer's tests ran beside the rest of the
platform's battery on a busy machine.

## What was wrong

The graphical installer reads the bootstrap through two pipes: its output,
and descriptor 3 for the stage events. Each pipe has its own reading thread.
The thread that read the output also waited for the exit and reported it,
without asking how far the other thread had come. On an idle machine the
event thread was always ahead. With every processor busy it was not:
`test_failure_code_reaches_the_interface` saw the exit with none of the six
events delivered, 28 times out of 60 under sixteen busy loops, and never in
40 idle runs.

On a real installation the failure page is drawn when the exit arrives, and
it names the phase of the last stage that had started. A stage that failed
right after it started could therefore be reported under the phase before
it.

## Fix

`InstallRun` reports the exit only after the event thread has read its pipe
to the end. What the bootstrap wrote before it exited is already in the
pipe, so this costs nothing. A process that outlives the bootstrap with
descriptor 3 still open would keep the pipe from ending; the exit waits for
that at most five seconds, then goes on without it.

## Test

`test_installation_run.Execution` hands the interface a slow event
callback and compares what it had received when the exit arrived: all six
events, for a successful and for a failed run. A second test leaves a
sleeping process with descriptor 3 open and requires the exit anyway. The
two older tests now read the events as they were at the exit, not later.

After the fix the same sixty runs under the same load all passed.
