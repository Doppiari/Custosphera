# Development installer medium

This medium is for installing on the team's own laptops until the official
ISO carries the graphical installer in its profile. It is not signed, so it
starts only with Secure Boot off.

`build` extends a reviewed live root with:

- the 132 reviewed GTK packages and their detached signatures, which the live
  system installs with `SigLevel = Required` before anything runs;
- the bootstrap, the installer and the planner tools;
- a bundle of this repository at the commit that was built.

At start-up `live-install.sh` opens the planner full screen under `cage`, as
root, with `CUSTOSPHERA_LIVE=1` and the Italian layout. In that mode the
planner shows Install instead of exporting the plan. seatd is not bound to a
VT, so the script stops tty1's root shell and parks the console on tty7 with
its keyboard off: otherwise the keystrokes typed into the installer, the disk
passphrase included, would also reach that shell. If the installer crashes
three times in a row, the console comes back on tty1.

The installation itself is `bootstrap --reviewed-plan PLAN --single-disk`,
fed by the form on standard input (see `tools/installation_run.py`). After
it, the repository is cloned into the new user's home with a first-steps
guide, `PRIMI-PASSI.md`, and the target is unmounted.
