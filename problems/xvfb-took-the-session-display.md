# The sphere contract's Xvfb took display :0 from Xwayland

Author: [importriri](https://github.com/importriri).

Status: corrected in the contract, software-verified.

## Symptom

On the Nitro, after a `verify.sh` run, every new X11 client of the Hyprland
session failed: `connect(/tmp/.X11-unix/X0)` gave "No such file or
directory", and Java and Xephyr would not start. Clients already connected
kept working, and Xwayland was still listening. The directory
`/tmp/.X11-unix` held `X0_` but no `X0`, and `/tmp/.X0-lock` was intact,
with Hyprland's pid. Only a new session brought X11 back.

## Root cause

`tests/network_sphere_contract.py` started its own Xvfb for the RHI render
with `-displayfd` and no display number. Xvfb then probes from :0. For a
path socket Xtrans unlinks the existing name before it binds, so the probe
of :0 succeeds even while Xwayland listens there with a live lock. Hyprland
0.56.2's Xwayland listens on the path sockets `X0` and `X0_` only, with no
abstract socket, so nothing refused the probe. The test server took `X0`,
and unlinked it again when it exited. Xwayland's socket kept listening, but
no new client could find it. While the contract ran, a new X11 client on :0
reached the test server, not Xwayland.

Two other parts of the picture matter for the fix. Given `-displayfd`, Xvfb
neither reads nor writes a lock file, even for a named display: started as
`Xvfb :99 -displayfd FD` beside a live `/tmp/.X99-lock`, it reported 99 and
ran. Without `-displayfd` the same command stops with "Server is already
active for display 99". And `systemd-tmpfiles` was not the cause: it keeps
a socket that is still listening.

## Fix

`PrivateDisplay` names the display itself. It starts at :99, skips every
number that has `/tmp/.X{n}-lock` or any entry `/tmp/.X11-unix/X{n}`, and
starts `Xvfb :{n} -displayfd FD -nolisten tcp -nolisten unix`. With
`-nolisten unix` the server has only its abstract socket, so it never writes
in the shared socket directory. A server that exits without reporting (for
example because another server holds the abstract socket of that number)
or that reports another number is stopped and reaped, and the next number
is tried. After eight refused starts the contract stops with an error. An
error other than "not found" while the contract checks a lock or socket name
stops the contract too. The RHI render itself, and its skip lines, did not
change.

## Regression proof

The contract checks the private display before any Xvfb of its own meets
the real `/tmp`:

- A stand-in Xvfb records its arguments. It exits on its first start,
  reports another number on its second and answers on its third. The names
  are looked up in a stand-in `/tmp` with a lock on :99 and an entry `X100`.
  Every start must name a display from :99, pass `-displayfd` and refuse
  both TCP and path sockets. The first number must be 101, the numbers must
  rise, the display must be the third number, and the first two servers
  must be gone. This part runs everywhere, CI included.
- Where Xvfb is installed, `bwrap` runs the contract with a private `/tmp`
  and network namespace. There a stand-in Xwayland listens on `X0` and
  `X0_` with a live `.X0-lock`, `.X99-lock` is held, and `X100` is a stale
  entry. The private display must be :101. A second one started at the same
  time must be :102. The socket directory must not change. After both stop,
  `X0` must be the same socket and must accept a connection, and the lock
  must be unchanged. Without `bwrap`, the contract prints that this part was
  skipped.

The mutations `private-display-auto-number`, `private-display-ignores-lock`,
`private-display-unix-socket` and `private-display-no-retry` in
`tests/MUTATIONS.md` turn the contract red. Restoring the bare `-displayfd`
reproduces the defect in the sandbox: "the private display took :0 from the
live Xwayland".

Nitro still has to show that a session keeps X11 after several `verify.sh`
runs.
