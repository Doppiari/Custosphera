# The Guardian could accept two focused outputs

Before it landed, the living wallpaper selected a monitor by name before it
checked focus. A second monitor reporting focus under a different name escaped
that check. Shared QML also opened the native command socket itself. The pilot
contract checked backend imports and command names, which missed the socket.

The compositor adapter now validates every monitor and requires one
focused connector across the entire reply. Its existing workspace stream
returns a numbered observation with no monitor list. A refusal withholds
the output and pointer, and the next request omits cursor position.

The adapter decodes each reply on its own, apart from the snapshot, and the
first contract sent it only well-formed objects: a break of that decoder
stayed green. `tests/guardian_desktop_contract.py` now runs the real
`workspace-watch` between a private event socket and a private command socket
that answers with raw bytes. It checks repeated fields, fragmented replies,
lock, a silent socket, an answer that is too long and recovery; contradictory
focus is checked on the adapter's own function.

The desktop does not ask yet: no unit sets the motion and the shell sends no
request. How the shell hides the effect on a refusal is checked when it does.
