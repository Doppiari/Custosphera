# The workspace message measured its own wrap, and the lab's Qt crashed

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified. The Qt 6.12 run in the nested lab
must confirm the crash is gone.

## Symptom

In the nested lab, `./verify.sh` failed level 0e with two segmentation
faults and nothing on stderr. It happened twice: on the commit that fitted
the focus segment beside stale readouts, and again after a merge with
`main`:

```text
Bar core focus contract: sway: Qt execution failed (-11): []
HyperLab Quickshell runtime contract: networks-loading failed (-11)
```

The lab runs Qt 6.12. On Arch's Qt 6.11.2 both contracts passed. The focus
contract passed 28 runs, sequential and parallel, and still passed with
the stack limited to 256 KiB. The first version of the segment, without the narrow-rail budget,
passed the same lab gate. Another unit's tree passed it on the same day.
In the runtime contract, `networks-disabled` passed and `networks-loading`,
the first scenario that moves the shell clock 91 seconds ahead so every
rail source goes stale, crashed.

## Cause

The narrow-rail budget let the `workspace-message` label in
`WorkspaceStrip.qml` wrap. Its width, line height and vertical offset all
read the label's own layout:

```qml
width: Math.min(implicitWidth, Math.max(1, strip.maximumMessageWidth))
lineHeight: width < implicitWidth ? 1 : 1.3
anchors.verticalCenterOffset: lineCount > 1 ? 0 : -1
```

When the text changes between "Workspaces unavailable" (149.8 px) and
"No workspaces reported" (152.1 px), the Text updates its implicit width
before the `width` binding catches up. For that moment `width <
implicitWidth`, so the line height drops to 1 from inside the Text's own
size update. That lays the label out again, on two lines although the
message fits a 257-pixel budget. Then the width catches up and the line
height goes back to 1.3. A probe on `onLineHeightChanged` saw this flip
pair on every stale/fresh change of `networks-loading`, and only once at
start-up in `networks-disabled`. Qt 6.11 survives the re-entered layout.
This is the only construct of the unit that re-enters a Text's layout
from that Text's own size notification, so it is the most likely crash in
a newer Qt. Qt 6.12 is not available here, so the crash itself was not
reproduced.

## Correction

A hidden twin `ShellLabel` with the same role, weight and text never wraps
and measures the message's single-line width. `messageWraps` compares
that width with the budget. The shown label's width, line height and
vertical offset read only `messageWraps`, the budget and the twin, never
the shown label's own size, so changing one of them cannot lay the same
label out again. The painted result is unchanged: a message that fits
keeps line height 1.3 and its 1-pixel lift, and a wrapped one gets line
height 1 at the budget width.

## Regression proof

`tests/bar_core_focus_contract.py` watches the label's `lineHeightChanged`
during the whole Sway and Hyprland scene. If the line height drops below
1.3 while the message's natural width fits the budget, the scene fails with
"the workspace message took the wrapped line height although it fits its
budget". The contract was red with the previous `WorkspaceStrip.qml` and is
green with the twin. `tests/MUTATIONS.md` ("Labelled focus segment")
restores the self-measured line height alone, and the self-measured width
with it. Both are red at the 1440-pixel rail, where the two messages fit
easily.
