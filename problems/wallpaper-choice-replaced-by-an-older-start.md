# A restarting wallpaper service put back an image older than the last choice

Author: [importriri](https://github.com/importriri).

Status: corrected in source and software-verified. The check on Nitro is
pending.

## Symptom

With Personal saved, Hyprpaper restarts and its hook runs
`privatestack-theme wallpaper-start`. While that request waits for the
compositor, the operator chooses Product. The choice succeeds and Product is
saved, then the older request ends: a personal photo is on the screen and the
shell says Product.

A review of the wallpaper code found this and three related faults. None was
reported from a laptop.

## Root cause

- **No order between changes.** `wallpaper-start` read the saved mode once and
  then tried up to ten times to set that image, up to five seconds a try.
  `mode-set`, `mode-toggle` and `next` set an image and wrote their files
  beside it. Nothing made one wait for the other.
- **Two readings of one file.** The controller read the first line and
  followed links, so a file with `personal` and then `product` selected the
  personal pool at every start. The shell trimmed the whole text and called
  the same file unknown.
- **Two folders.** The controller honours `XDG_CONFIG_HOME`; the shell always
  read `$HOME/.config`.
- **The shell's start.** An earlier design restored the wallpaper before the
  shell started, so a compositor that never answered could have kept the
  shell away. The units in this repository never did this, but no check said so.

## Fix

Every command that sets an image holds an exclusive lock on
`wallpaper.lock`, in the controller's state folder, from reading the choice
to saving it. `wallpaper-start` takes it again for each try and reads the
choice again inside it. The commands under the lock get no copy of its
descriptor: the adapter runs `hyprctl` in a process group of its own, which
survives when the hook's five seconds end, and would have kept the lock. The
bar, the shell and the user are told after the lock is released.

A change waits at most 30 seconds for the lock and then fails without
changing anything.

`saved_mode` is the only reading of the choice. It accepts one whole word and
at most one newline, in a regular file, with neither the file nor its folder
a link. `mode-get` prints that word and writes nothing. The shell runs it at
its start and at every appearance refresh, and no longer knows the path. A
choice made while the settings folder is a link is refused, because it could
not be read back.

The two units are unchanged. The shell's unit runs only the shell, and
Hyprpaper's hook keeps its limit and its leading `-`.

## Checks

`tests/desktop_theme_contract.py` runs the real controller with a compositor
that can hold a request back:

- a personal start is held, Product is chosen, the request is let go; once it
  succeeds and once it is refused, so that the start tries again. The screen,
  the saved mode and `mode-get` all say Product;
- the hook's own `timeout 5s` stops a start whose request never ends. The
  next choice succeeds while that request is still there;
- each command that sets an image waits while another process has the lock,
  and two toggles or two steps at once count as two;
- repeated lines, other words, a file without read permission, links and a
  folder in place of the file show Product and are left as they are;
- with two settings folders only the effective one is read, and the shell
  names neither;
- the two units hold exactly the commands above.

`tests/host_quickshell_runtime_contract.py` runs the shell's side: one
reading at the start, one more after a refresh that came during a reading,
and Unknown for a refusal, for a program that cannot start and for every
unclear text. The breaks tried on these checks are in
[`MUTATIONS.md`](../tests/MUTATIONS.md).
