# Roadmap duplicate gates hid in evidence and list markers

Found on 2026-12-07 while reviewing the roadmap contract.

## What was wrong

A checked copy of an open hardware gate could carry evidence and appear to
have different task text. An asterisk list marker hid another copy from the
contract. Conversely, a repeated task in a fenced example was counted as a
real duplicate.

## Fix

The documentation contract collects tasks across unordered and ordered
Markdown list markers and skips fenced examples. It keeps evidence for
checking the claim and strips recognized evidence annotations from the text
used to identify duplicate tasks. The refusal points to the original line.

## Test

The contract refuses a repeated gate with changed wrapping, case, list
marker, checked mark or evidence. The same task inside a code fence passes.
The mutation catalogue records the checks against copies in the real roadmap.
