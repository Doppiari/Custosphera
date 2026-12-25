# The panel stayed off after a short idle inhibit

Author: [importriri](https://github.com/importriri).

Status: fixed in software. The check on the Nitro is open. The cause is read
from the log and has not been reproduced on purpose.

## Symptom

On the Nitro on 2026-12-25 the laptop was awake and locked with its panel
off. A key was pressed and the right password typed, and the panel stayed
black. The operator switched a working laptop off.

## Timeline

From the journal, with hyprland 0.56.2 and hypridle 0.1.8-2:

| Time | What happened |
| --- | --- |
| 13:10:47 | The 600-second rule idles and the session locks. |
| 13:15:47 | The 900-second rule idles and `dpms disable` turns the panel off. |
| 13:17:21 | Three systemd idle inhibits come and go within one second: udisks is attaching a loop image. |
| 13:27:21 | Exactly 600 seconds later the 600-second rule idles a second time. |
| 13:32:07 | A key is pressed. Only the 600-second rule resumes. |
| 13:32:11 | The password is accepted, with the panel still off. |
| 13:33 | The laptop is switched off. |

## Root cause

The only thing that turned the panel back on for somebody who returned to an
awake laptop was the `on-resume` of the 900-second rule. The short inhibit
had started both rules again. At 13:32:07 the 900-second rule had not reached
its time a second time, so it had nothing to resume, and `dpms enable` never
ran.

Any program that inhibits idle for a moment while the panel is off has the
same effect.

## Fix

The host's Hyprland configuration sets `misc.key_press_enables_dpms` and
`misc.mouse_move_enables_dpms`. Both are off by default. The compositor sees
every key and pointer movement, so the panel no longer depends on which rule
was waiting. The `on-resume` stays as the second way.

Read in the Hyprland 0.56.2 source:

- `CInputManager::setupKeyboard` (`src/managers/input/InputManager.cpp`) and
  `CPointerManager::attachPointer` (`src/pointer/PointerManager.cpp`) test the
  options in the listeners of the devices themselves. Neither asks whether
  the session is locked.
- They act when `m_dpmsStateOn` is false. `Actions::dpms`
  (`src/config/shared/actions/ConfigActions.cpp`) writes that value, and it is
  the function behind `hl.dsp.dpms`, which the compositor adapter uses to turn
  the panel off. The listeners call the same function to turn it on.

A mouse button or a wheel turned without any movement does not count: those
listeners do not test the option.

The guest's configuration names neither option. Guests never touch display
power.

## Regression proof

`tests/host_hyprland_parity_contract.py` runs the rendered host configuration
in real Lua and reads what `hl.config` receives: both options must be `true`
under `misc` and appear nowhere else. `tests/render.yml` asks the same of the
file Ansible renders, with its real input and palette modules. The mutations
are in `tests/MUTATIONS.md`.

`Hyprland --verify-config` of the installed 0.56.2 accepts the rendered file,
and refuses it when one option is misspelt.

On the Nitro, still to do: with the panel off, take a short inhibit from a
second connection (`systemd-inhibit --what=idle true`), wait a few seconds and
press a key. The lock screen must be visible. Then the same with the pointer.
