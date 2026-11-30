#!/usr/bin/env python3
"""No QML source names anything with a word the older supported Qt reserves.

CI parses the shell with Ubuntu 26.04's Qt 6.10.2; the Nitro and the bench
run Arch's Qt 6.11.2. In QML mode the 6.10.2 lexer returns its own token for
the ECMAScript 3 future reserved words below and for `final`, and the
6.10.2 grammar's JsIdentifier rule accepts none of them, so a variable,
parameter, property or id spelt that way is a syntax error there. Qt 6.11
moved the same words into JsIdentifier (or stopped reserving them), so the
same source loads on Arch and every local run stays green. That gap hid
`const long` (problems/sfere-seal-qml-tick-name.md) and `const transient`
(problems/qml-identifier-reserved-by-older-qt.md) until CI.

This contract reads every QML file of the repository with comments and
string literals removed and refuses each of those words wherever QML does
not expect a type: after `property`, inside `list<...>`, or as the type of
a signal parameter. `int` and `double` stay legal there, as Qt 6.10 allows.

What this does not prove: that a file parses. The runtime contracts load
the shell under whatever Qt is installed; CI loads it under Qt 6.10.2.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from host_quickshell_qml_wiring_contract import strip_noise

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab"

# Reserved in QML mode by Qt 6.10.2 (qqmljskeywords_p.h) and absent from its
# JsIdentifier rule (qqmljs.g), yet accepted as identifiers by Qt 6.11.2.
RESERVED_BY_QT_6_10 = frozenset({
    "abstract", "boolean", "byte", "char", "double", "final", "float", "goto",
    "implements", "int", "interface", "long", "native", "package", "private",
    "protected", "public", "short", "synchronized", "throws", "transient",
    "volatile",
})

WORD = re.compile(r"[A-Za-z_$][\w$]*")
PROPERTY_TYPE = re.compile(r"\bproperty\s+([A-Za-z_$][\w$]*)")
LIST_TYPE = re.compile(r"\blist\s*<\s*([A-Za-z_$][\w$]*)")
SIGNAL = re.compile(r"\bsignal\s+[A-Za-z_$][\w$]*\s*\(")
SIGNAL_PARAMETER_TYPE = re.compile(r"(?:\(|,)\s*([A-Za-z_$][\w$]*)\s+[A-Za-z_$][\w$]*")


def require(condition: bool, message: str) -> None:
    if not condition:
        print(f"QML identifier contract: {message}", file=sys.stderr)
        raise SystemExit(1)


def sources() -> list[Path]:
    """Every QML file outside hidden directories, the shell's included."""
    found = sorted(path for path in ROOT.rglob("*.qml")
                   if not any(part.startswith(".") for part in path.relative_to(ROOT).parts))
    require(SHELL / "ShellIpc.qml" in found, "the shell sources were not found")
    for path in found:
        require(path.is_file() and not path.is_symlink(),
                f"{path.relative_to(ROOT)} is not a regular file")
    return found


def type_positions(code: str) -> set[int]:
    """Offsets where QML expects a type name rather than a name."""
    positions = {match.start(1) for match in PROPERTY_TYPE.finditer(code)}
    positions |= {match.start(1) for match in LIST_TYPE.finditer(code)}
    for match in SIGNAL.finditer(code):
        close = code.find(")", match.end())
        require(close >= 0, "a signal declaration has no closing parenthesis")
        span = code[match.end() - 1:close]
        offset = match.end() - 1
        positions |= {offset + found.start(1) for found in SIGNAL_PARAMETER_TYPE.finditer(span)}
    return positions


def misuses(path: Path) -> list[str]:
    code = strip_noise(path.read_text(encoding="utf-8"))
    allowed = type_positions(code)
    found: list[str] = []
    for match in WORD.finditer(code):
        if match.group() in RESERVED_BY_QT_6_10 and match.start() not in allowed:
            line = code.count("\n", 0, match.start()) + 1
            found.append(f"{path.relative_to(ROOT)}:{line} uses `{match.group()}`, "
                         "which Qt 6.10 reserves, as a name")
    return found


def main() -> int:
    files = sources()
    found = [entry for path in files for entry in misuses(path)]
    for entry in found:
        print(f"QML identifier contract: {entry}", file=sys.stderr)
    if found:
        return 1
    print(f"QML identifier contract: OK ({len(files)} QML files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
