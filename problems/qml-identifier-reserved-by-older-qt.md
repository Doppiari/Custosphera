# A local named transient broke the navigation routes on CI's Qt

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified.

## Symptom

CI went red on `main` in `tests/documentation_capture_contract.py`, while
the same contract passed on Arch:

```text
HyperLab Quickshell runtime contract: navigation routes failed (255)
file:///tmp/hyperlab-runtime-.../scenario.qml:108 Type ShellIpc unavailable
file:///tmp/hyperlab-runtime-.../ShellIpc.qml:317 Expected token `identifier'
```

## Cause

The `navigate` target's `current()` in `ShellIpc.qml` collected the open
launcher or panel route in `const transient`. Ubuntu 26.04 ships Qt 6.10.2.
Its QML lexer returns `T_TRANSIENT` for `transient` in QML mode, and its
grammar's `JsIdentifier` rule lists only `T_IDENTIFIER` and the contextual
words (`property`, `signal`, `readonly`, `on`, `get`, `set`, `from`,
`static`, `of`, `as`, `required`, `component`), so the declaration is a
syntax error and `ShellIpc` cannot load. Arch's Qt 6.11.2 adds the QML
reserved words and `final` to `JsIdentifier`, and no longer reserves
`int`, `long`, `double` and the other Java type names, so the same source
loads and every local run stayed green.

This is the second time: `problems/sfere-seal-qml-tick-name.md` renamed a
`const long` for the same reason, without a check that would catch the
next word.

## Correction

The local is now `transientRoutes`. The `current()` answer keeps its
`"transient"` key, so `tools/docs/capture-shell` reads the same JSON.

`tests/host_quickshell_qml_identifier_contract.py` reads every QML file of
the repository with comments and strings removed, and refuses each word
Qt 6.10.2 reserves in QML mode but Qt 6.11.2 accepts as a name, wherever
QML does not expect a type: after `property`, inside `list<...>` and as a
signal parameter's type are the only accepted places. It runs without Qt,
so the gap between the two parsers is closed on every machine.

## Regression proof

`tests/MUTATIONS.md` ("QML names Qt 6.10 reserves") restores `transient`
and `long` and names a property `final`; each turns the contract red with
the file and line. The tree's 248 `int` type tokens stay accepted. The
Qt 6.10.2 parse itself is checked by CI, not here: Arch has no Qt 6.10.

## It came back in a scene held as text

On 2026-12-25 CI went red again, with every local run green:

```text
HyperLab Quickshell runtime contract: clipboard-notice failed (255)
file:///tmp/hyperlab-runtime-.../scenario.qml:568 Expected token `identifier'
```

The `clipboard-notice` scene of `tests/host_quickshell_clipboard_contract.py`
named a local `long`. The check above read only `.qml` files, and this scene is
a string in a Python file until the test writes it to a temporary directory.

The local is now `longest`. The check also reads the strings of every Python
file, joins the parts of a sum or an f-string, and looks inside the script's
own literals, because `Qt.createQmlObject("...")` holds QML too. A string counts
when it binds a name the way QML or its script does; C, Lua and prose do not. A
member such as `state.transient` is legal there: Qt 6.10.2 loads the navigation
scene that reads it.

The Qt 6.10.2 libraries of the `PySide6-Essentials` 6.10.2 wheel, with a small
loader in place of `qmlscene`, gave CI's error at the same line with the old
name. With the new one all eight scenes of the contract pass there, and on Qt
6.11.2. `tests/MUTATIONS.md` ("QML names Qt 6.10 reserves in scenes held as
text") lists the breaks of the check.

The tree now holds no such name, so a check that stopped looking would stay
green. Each run therefore also reads short samples through the same call as the
tree's files, and fails when a bad one passes or a good one is refused.

What it cannot see: a name put together while the test runs, and QML in a file
that is neither `.qml` nor `.py`. The step that removes strings, shared with the
wiring check, knows neither template literals nor regular expressions: an
apostrophe between backticks, or a quote in a regular expression, starts a
string there and hides the code up to the next such quote. For example,
``const a = `it's`; const long = 1;`` passes. The same holds for `.qml` files.
