# Qt 6.12 converted the Guardian socket monitor list

An earlier version of the living wallpaper read the compositor's command
socket in QML. The nested verifier connected it to a private compositor
socket. The compositor received the lock and monitor requests, but the
wallpaper never exposed the effect or asked for the pointer.

The collector received and parsed the replies. On Qt 6.12.0, sending the
parsed values through a `var` signal converted the nested monitor array to
an array-like object. The receiver's `Array.isArray` check refused it.

The first repair passed the JSON fields as strings and parsed them after
delivery. That passed on Qt 6.12.0 with Quickshell 0.3.2 and on Qt 6.11.2 with
Quickshell 0.3.1. The [compositor adapter](guardian-compositor-observations.md)
now parses the entire reply instead, so no monitor list reaches QML: its
answer holds the output's name and the pointer, on one line.

`tests/guardian_desktop_contract.py` checks that line on private sockets. The
desktop does not ask yet, so nothing in QML reads it today.
