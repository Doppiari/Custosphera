# Development installer medium

This medium is for installing on the team's own laptops until the official
ISO carries the graphical installer in its profile. It is not signed, so it
starts only with Secure Boot off.

`build` extends a reviewed live root with:

- the 132 reviewed GTK packages and their detached signatures, which the live
  system installs with `SigLevel = Required` before anything runs;
- the bootstrap, the installer and the planner tools;
- a bundle of this repository at the commit that was built.

It also renames the boot menu entry to Custosphera and starts the kernel
quietly, so the screen goes from the menu to the installer. The entry lives
in the EFI partition appended to the image; `esp-file.py` rewrites that one
file inside its existing clusters, so no FAT tool is needed and every other
byte of the partition stays the same.

At start-up `live-install.sh` opens the guided installer
(`installation_plan.py --installer`) full screen under `cage`, as root, with
`CUSTOSPHERA_LIVE=1` and the Italian layout. seatd is not bound to a
VT, so the script stops tty1's root shell and parks the console on tty7 with
its keyboard off: otherwise the keystrokes typed into the installer, the disk
passphrase included, would also reach that shell. If the installer crashes
three times in a row, the console comes back on tty1.

The installation itself is `bootstrap --reviewed-plan PLAN --single-disk`,
fed by the form on standard input (see `tools/installation_run.py`). After
it, the repository is cloned into the new user's home with a first-steps
guide, `PRIMI-PASSI.md`, and the target is unmounted.
