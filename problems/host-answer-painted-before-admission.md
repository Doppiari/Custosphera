# A new Host answer was painted Unknown before its room was counted

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the focus accent contract and the
latency fixture of the Quickshell runtime contract.

## Symptom

CI failed on `main` at 442254c in
`tests/fixtures/surface_exit_latency.py`. In the pass where a Host window
starts an SSH that connects later, the window's border went straight from the
theme to Unknown, then to the network, without the Host grey it should have
shown first. The first journal line of that pass was
`{"event":"accent","identity":null,"state":"capacity"}`: the service said
that the window's proof did not fit in its second, with one window open and
answers that take a few milliseconds. The same fixture passed on a desktop
computer every time.

## Root cause

The painter thread decides which Host windows it can keep proven within a
second (`admit_hosts()`) once per pass, before it paints. While it paints it
takes in whatever the focus loop reported meanwhile, before each write, so
that nothing waits for the next pass. Those answers were painted without the
decision: a window that had just turned Host was still counted as not
admitted, which `wanted_border()` shows as Unknown and `write()` journals as
`capacity`.

The focus loop runs in its own thread. Whenever its Host answer arrived after
that pass's decision (during a receipt save, during another window's write,
or between the decision and the first write), the window wore Unknown until
the next pass. On a fast machine the gap is too short to hit; the CI runner
hit it.

## Fix

`Borders.drain()` decides again whenever it took in an answer or a focus
change. Every answer is therefore admitted, or not, before it is painted, as
the painter's own resolver answers already were in `ask()`.

## Regression proof

`tests/focus_provenance_accent_contract.py` (`check_answer_during_write`)
hands the focused window's Host answer to the painter while it writes another
window's border, on the contract's own clock. The focused window's next
border must be Host grey with no `capacity` line. Before the fix it went
through Unknown first. The latency fixture keeps measuring the same path with
real threads.
