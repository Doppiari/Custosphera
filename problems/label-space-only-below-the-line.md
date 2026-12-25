# The words of a button stood too high, and a card cut its buttons

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified.

## Symptom

In almost every button of the shell the words stood 2.5 to 3.5 pixels above
the middle. On USB devices and Workbench the buttons of the first card had no
bottom edge; those of the other cards had one.

## Cause

`ShellLabel.qml` gave every text a line height of 1.3. For Qt a proportional
line height makes the line taller but leaves the letters at its top, so all
the added space is below them. A control centres the whole label, space
included, and the words come out too high.

The same factor made every height a fraction: 22.1 pixels for body text, 20.8
for metadata, 28.6 for a card's heading. A card measures its content exactly
and clips it, so nothing was too small on paper: the first USB card held 93.4
pixels of content in 93.4 pixels. The clip, though, ends on a whole pixel of
the screen. The first card stood at 232.3 and its content ended at 341.7: the
edge of its buttons was in the row the clip left out. The next cards stood at
other fractions, and rounding kept their edge.

That the fractions were the cause was a deduction, so it was tested alone.
With whole heights and an unchanged `ShellCard.qml` the edge is there.

## Correction

A text that can only be one line has a line height of 1, and the same space
as before is divided above and below it. When that space is odd the last pixel
goes where it brings the capitals nearer the middle. A text that may wrap
keeps 1.3 between its lines. Both heights are rounded once, for the line, so
they are whole for any number of lines.

`FontMetrics` reports 15.72 pixels for a 13-pixel font, while Qt gives the
line 16: the height has to be rounded up before it is multiplied, or the
result is a fraction again. The label never reads its own size, which would
lay the text out again from inside its own layout
([an earlier defect](bar-workspace-message-measured-its-own-wrap.md)).

The panel under the seal keeps room for three lines of a network's rule. It
worked that out from the font's own 15.72 pixels and came to 61.9; it now
takes three of the label's whole lines, 63.

The focus item in the bar stacks two lines on a narrow rail and had asked for
a line height of 1; it now asks for no space above and below.

## Regression proof

`tests/shell_finish_contract.py` draws every text role in a control of every
height and finds the capitals in the picture, reads the height of every label
on every page of the workspace, in the System panel and in the launcher, at
1920 and 800 pixels wide, with and without networks to show, and compares the
top and bottom edge of the buttons on the cards pixel by pixel. On the
previous shell it was red for all three: 4.5 pixels off the centre for the
largest text, a title 32.5 pixels high, and `Allow once` without its bottom
edge. `tests/MUTATIONS.md` ("Words, card edges and icons") records the breaks.

Not covered: the bar's "Workspaces unavailable" message sets its own line
height and keeps its 20.8 pixels. Not proved here: an output scale other than
1, where a whole pixel of the shell is not a whole pixel of the screen.
