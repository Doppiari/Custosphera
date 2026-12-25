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
(problems/qml-identifier-reserved-by-older-qt.md) until CI, and then a second
`const long`, in a scene that a Python contract holds as a string.

This contract reads every QML file of the repository with comments and
string literals removed and refuses each of those words wherever QML does
not expect a type: after `property`, inside `list<...>`, or as the type of
a signal parameter. `int` and `double` stay legal there, as Qt 6.10 allows.

It also reads the strings of every Python file, where the contracts and tools
keep the scenes they run. A string counts as QML or script when it binds a
name the way they do, so C, Lua and prose are left alone. There a member
(`state.transient`) is legal, as Qt 6.10 allows. The tree holds no misuse, so
each run also reads the samples below: were one of the bad ones to pass, the
contract would fail instead of having stopped looking.

What this does not prove: that a file or a scene parses. The runtime contracts load
the shell under whatever Qt is installed; CI loads it under Qt 6.10.2.
"""

from __future__ import annotations

import ast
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

RESERVED = re.compile(r"\b(?:" + "|".join(sorted(RESERVED_BY_QT_6_10)) + r")\b")
# A literal of the script can hold QML of its own: Qt.createQmlObject("...").
LITERAL = re.compile(r"""(["'])((?:\\.|(?!\1)[^\\\n])*)\1""")
# Every way QML or its script gives something a name. C's `const char *x` and
# Lua's `function(byte)` do not match: script needs `=`, `of`, `in` or a brace.
BINDS_A_NAME = re.compile(r"""
    \b(?:const|let|var)\s+(?:[\w$]+|\[[^\]]*\]|\{[^}]*\})\s*(?:[=;,]|of\b|in\b)
    | \bfunction\b\s*[\w$]*\s*\([^)]*\)\s*(?::\s*[\w$]+\s*)?\{
    | (?:[\w$]|\))\s*=>
    | \bcatch\s*\(\s*[\w$]+\s*\)
    | \bproperty\s+[\w$.]+(?:\s*<[^>]*>)?\s+[\w$]+\s*(?:[:;}]|$)
    | \bsignal\s+[\w$]+\s*(?:[(;}]|$)
    | \bid\s*:\s*[\w$]+\s*(?:[;}]|$)
""", re.VERBOSE | re.MULTILINE)

# Python sources that hold a scene. `NAME` stands for a reserved word, put in when
# the contract runs so that it does not refuse its own file. Every way to give a
# name, and every step that finds the text, has a sample that needs it.
REFUSED = tuple(sample.replace("NAME", "long") for sample in (
    r"""x = 'const NAME = 1;' """,
    r"""x = 'let NAME = 1;' """,
    r"""x = 'var NAME;' """,
    r"""x = 'for (const [a, NAME] of rows) use(a);' """,
    r"""x = 'for (const {NAME} of rows) use(1);' """,
    r"""x = 'for (const NAME in rows) use(1);' """,
    r"""x = 'const all = [...NAME];' """,
    r"""x = 'function key(NAME) { }' """,
    r"""x = 'function key(NAME): bool { }' """,
    r"""x = 'rows.map(NAME => 1)' """,
    r"""x = 'rows.map((a, NAME) => 1)' """,
    r"""x = 'try { } catch (NAME) { }' """,
    r"""x = 'property int NAME: 0' """,
    r"""x = 'property list<int> NAME' """,
    r"""x = 'signal moved(int NAME)' """,
    r"""x = 'signal NAME' """,
    r"""x = 'Item { id: NAME }' """,
    r"""x = 'Qt.createQmlObject("Item { property int NAME: 0 }", window)' """,
    r"""x = r'Qt.createQmlObject("Item { objectName: \"a\"; property int NAME: 0 }", window)' """,
    r"""x = 'const a = "' + name + '"; const NAME = 1;' """,
    r"""x = f'const a = "{name}"; const NAME = 1;' """,
    r"""x = 'a' + build('const NAME = 1;') """,
))
ACCEPTED = (
    r"""x = 'const kind = state.transient;' """,
    r"""x = 'property int count: 0' """,
    r"""x = 'property list<int> counts: []' """,
    r"""x = 'signal moved(int count, double by)' """,
    r"""x = 'const kind = "long"; // a long word' """,
    r"""x = 'static const char *name = 0; int main(void) { return 0; }' """,
    r"""x = 'return (value:gsub(".", function(byte) return byte end))' """,
    r"""x = 'a long line, and a short one' """,
)


def require(condition: bool, message: str) -> None:
    if not condition:
        print(f"QML identifier contract: {message}", file=sys.stderr)
        raise SystemExit(1)


def sources(suffix: str, known: Path) -> list[Path]:
    """Every file with this suffix outside hidden directories, `known` included."""
    found = sorted(path for path in ROOT.rglob("*" + suffix)
                   if not any(part.startswith(".") for part in path.relative_to(ROOT).parts))
    require(known in found, f"{known.relative_to(ROOT)} was not found")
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


def pieces(node: ast.AST) -> list[ast.AST]:
    """The parts, in order, of a text written as a sum or an f-string."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return pieces(node.left) + pieces(node.right)
    if isinstance(node, ast.JoinedStr):
        return [part.value if isinstance(part, ast.FormattedValue) else part for part in node.values]
    return [node]


def texts(tree: ast.AST) -> list[tuple[int, str]]:
    """Each whole text of a Python file, with the line it starts on.

    A part that is only known when the file runs stands as `_`.
    """
    found: list[tuple[int, str]] = []
    waiting = [tree]
    while waiting:
        node = waiting.pop()
        if not isinstance(node, (ast.BinOp, ast.Constant, ast.JoinedStr)):
            waiting.extend(ast.iter_child_nodes(node))
            continue
        parts = pieces(node)
        known = [isinstance(part, ast.Constant) and isinstance(part.value, str) for part in parts]
        if any(known):
            found.append((node.lineno, "".join(
                part.value if text else "_" for part, text in zip(parts, known, strict=True))))
        for part, text in zip(parts, known, strict=True):
            if part is node:
                waiting.extend(ast.iter_child_nodes(node))
            elif not text:
                waiting.append(part)
    return sorted(found)


def embedded_misuses(source: str) -> list[str]:
    """The same words, as names in the QML or script a Python source holds."""
    found: dict[str, None] = {}
    held = [(start, text) for start, text in texts(ast.parse(source))
            if RESERVED.search(text)]
    held += [(start, re.sub(r"\\(.)", r"\1", literal.group(2)))
             for start, text in held for literal in LITERAL.finditer(text)]
    for start, text in held:
        code = strip_noise(text)
        if not BINDS_A_NAME.search(code):
            continue
        allowed = type_positions(code)
        for match in RESERVED.finditer(code):
            before = code[:match.start()].rstrip()
            member = before.endswith(".") and not before.endswith("...")
            if match.start() in allowed or member:
                continue
            line = code[code.rfind("\n", 0, match.start()) + 1:].split("\n", 1)[0].strip()
            found[f"text from line {start}: `{match.group()}`, "
                  f"which Qt 6.10 reserves, is a name in `{line}`"] = None
    return list(found)


def main() -> int:
    files = sources(".qml", SHELL / "ShellIpc.qml")
    holders = sources(".py", Path(__file__).resolve())
    found = [entry for path in files for entry in misuses(path)]
    # The samples go through the same call as the tree's files.
    held = [(str(path.relative_to(ROOT)), path.read_text(encoding="utf-8")) for path in holders]
    held += [(f"sample {sample.strip()}", sample) for sample in REFUSED + ACCEPTED]
    embedded = [(name, entry) for name, source in held for entry in embedded_misuses(source)]
    refused = {f"sample {sample.strip()}" for sample in REFUSED}
    missed = refused - {name for name, _ in embedded}
    found += [f"{name} is no longer refused" for name in sorted(missed)]
    found += [f"{name}, {entry}" for name, entry in embedded if name not in refused]
    for entry in found:
        print(f"QML identifier contract: {entry}", file=sys.stderr)
    if found:
        return 1
    print(f"QML identifier contract: OK ({len(files)} QML files, {len(holders)} Python files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
