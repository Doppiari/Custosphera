# A focus answer that left fullscreen out showed a bare desktop

The shell reads a focus answer without the `fullscreen` member as "not
fullscreen": the ring around a fullscreen guest only needs to know when
the compositor says true. The first version of the Guardian's reading
reused that value. An answer with no window and no `fullscreen` member
therefore counted as proof that nothing covers the desktop, although
nobody had said so.

Both adapter backends always send the member, so no real answer took this
path. It was found by replaying the state's code on an answer with the
member removed.

The state now also keeps whether the compositor said false, and
`guardianDesktopExposed` requires that. The ring and the provenance of
the focused window read the answer as before. The `guardian-desktop`
scenario of `tests/host_quickshell_runtime_contract.py` gives a bare
answer, then the same answer without the member, and requires the desktop
to stop being bare while the focus source stays healthy.
