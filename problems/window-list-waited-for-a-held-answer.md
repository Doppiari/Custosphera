# The list of windows waited for whoever held the answer open

Author: [importriri](https://github.com/importriri).

Status: corrected in the adapter, software-verified on Arch Linux, also with a
stand-in for the `timeout` of Ubuntu 26.04. A hosted run has not been observed
with it.

## Symptom

CI failed at `736dcf2` in `tests/compositor_windows_list_contract.py`:

```text
Compositor windows list contract: contract 4: a compositor that does not answer is told after 20.0 s
```

The verb promises an error within two seconds. The same contract passed on
Arch Linux.

## Cause

`windows-list` ran `timeout --signal=KILL 0.7s hyprctl ... -j` and read the
answer until its end, without a limit of its own. The end of a pipe comes when
every process that holds it has closed it, not when the client is dead. The
limit held only if `timeout` ended all of those processes.

The contract's compositor that does not answer is a Bash script that runs
`sleep 20`: two processes. GNU `timeout`, on Arch, kills its whole group. The
one of Ubuntu 26.04 kills only the program it started, as
[an earlier note](ci-timeout-kills-only-the-direct-child.md) explains, so
`sleep` kept the pipe and the adapter waited for it.

That note corrected its stand-in, because the helper there promised nothing
about such a process. Here the limit is the adapter's own promise, and it was
broken on Arch too: a client that answers, ends well and leaves a process
behind ends `timeout` at once, with nothing killed. The adapter then waited
twenty seconds and published the list as if nothing had happened.

The real `hyprctl` is not known to start another process, so this has not been
seen on a desktop.

## Correction

The adapter no longer runs `timeout` for this verb. It starts `hyprctl` in a
session of its own, gives the whole answer, its end included, the same 0.7
seconds, and gives no list without it. The client's process group is killed on
every way out, also when the client answered, failed, or had already ended when
an interrupt came.

The order matters. A group has the number of its first process, and that number
is free for others once the process has been waited for. Python's
`communicate()` waits before it returns, and before it reports an interrupt, so
a kill after it could in principle reach another group. The adapter reads the
answer itself and sees the end of the client through a pidfd, which does not
wait for it; it kills the group and only then waits. It looks at the time once
more after the last event of the answer, as `communicate()` does, because the
wait for an event can end a little later than it was asked to.

The client no longer gets the error output of the command either. A process
that kept only that open did not hold the adapter, but it held whoever read
both outputs, for twenty seconds in the contract.

Two limits remain. A process that leaves the client's group is not killed; it
holds nobody up. An adapter whose Python is itself killed, rather than
interrupted, kills nothing.

The two seconds and the contract's stand-ins did not change.

## Regression proof

Contract 4 has compositors whose client, for the windows or for the screens,
leaves a process that holds its answer, its errors or nothing, and an interrupt
after the client has ended. Each process left in the group must have ended. One
that leaves the group is not killed; the contract requires only that the command
does not wait for it, and ends it itself. The case counts only when that process
was written down, held the answer until the limit and was still alive after the
command.

The last event of an answer comes 0.4 milliseconds before the limit, which
gives a list, and at the limit and 0.4 milliseconds after it, which do not. It is
the end of the output once and the end of the client once. The contract moves the adapter's
clock there, so the speed of the computer changes nothing.

The contract adopts what the commands leave behind, so it can tell an ended
process that nobody has waited for from a running one, and signals only its own
children. The adapter's Python runs with a `waitpid` and a `killpg` that treat
a number as given to somebody else as soon as its process was waited for: a
signal to it is written down, not sent, and is red.

With the adapter as it was, a client that leaves a process holding its answer is
red on Arch with the installed `timeout`. With a `timeout` that signals only its
child, placed first in the `PATH`, the old adapter was red here with the line CI
printed (20.1 seconds) and the corrected one is green.

The mutations are in `tests/MUTATIONS.md`.
