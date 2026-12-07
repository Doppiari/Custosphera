# Roadmap duplicate gates hid in evidence and list markers

Found on 2026-12-07 while reviewing the roadmap contract.

## What was wrong

A checked copy of an open hardware gate could carry evidence and appear to
have different task text. An asterisk list marker hid another copy from the
contract. Conversely, a repeated task in a fenced example was counted as a
real duplicate. Skipping fenced examples introduced another error. A fence
inside a list item could hide a checked hardware claim that followed the
item, and a fence left open at the end could hide the rest of the roadmap.

## Fix

The documentation contract collects tasks across unordered and ordered
Markdown list markers and skips fenced examples. It keeps evidence for
checking the claim and strips recognized evidence annotations from the text
used to identify duplicate tasks. The refusal points to the original line.
A nested example ends at its list boundary. The contract refuses an open
fence at end of file and accepts only a space or lowercase `x` as a task mark.

## Test

The contract refuses a repeated gate with changed wrapping, case, list
marker, checked mark or evidence. The same task inside a code fence passes.
Fixtures also require a later Nitro claim at the list boundary to carry its
own evidence and refuse unclosed fences and uppercase marks. The mutation
catalogue records these regressions.
