#!/usr/bin/env python3
"""Tell whether the initramfs mkinitcpio builds can open the disk the boot
entries name.

roles/vfio_boot writes entries with rd.luks.name=<UUID>=cryptroot. Only the
sd-encrypt hook of a systemd initramfs reads that; the older encrypt hook
reads cryptdevice= and ignores it. On an Arch encrypted that other way the
entries would be written, one made the default, and the computer would no
longer open its disk. The role runs this before its first write.

What is read is what `mkinitcpio -P` (mkinitcpio 42) reads, as data, never
sourced and never run:

  --config   the main file, then every *.conf of the directory named after
             it with .d, in the order of `sort -V`; the last HOOKS wins.
  --pending  NAME=FILE: FILE is read as the drop-in NAME, in place of an
             installed one. The caller is about to install it, and hooks
             that only the replaced file sets would be lost.
  --presets  every *.preset there. A preset that names a configuration has
             mkinitcpio read that file alone, without the drop-ins.
  --images   also name the files `mkinitcpio -P` writes from the presets.

The files are shell. This understands NAME=value and NAME+=value where the
value is literal words, quoted or not, or an array of them, also over
several lines. A value of another variable may read a variable ($NAME,
${NAME}); HOOKS, a preset's configuration and its options may not. Anything
else, a command, a sourced file, any other expansion, is a refusal with the
file and the line: it is not guessed.

systemd, block, sd-encrypt and filesystems must all be among the hooks;
their order is not judged. A preset may pass mkinitcpio one kind of option,
-S or --skiphooks with a list that keeps those four (the fallback image of
older installations skips autodetect); any other option is not read here,
so it is refused.

`mkinitcpio -P` writes, for every name in PRESETS of every preset, the file
of NAME_image and the unified kernel image of NAME_uki (NAME_efi_image where
NAME_uki is not set). With --images the caller can distinguish an
initramfs built before the configuration from one built after it. A file
named from a variable, as an array or by a path that does not start at /,
and presets that name no file at all, are refused: which file to look at
would be a guess.

mkinitcpio orders the drop-ins with `sort -zVu`. Two names that version
order cannot tell apart, such as 01-x.conf and 1-x.conf, are one name to
-u, and only the one the directory happened to list first is read. Such a
pair is refused.

mkinitcpio sources the main file and the drop-ins joined end to end. A file
that another follows must end with a line break, or its last line and the
first line of the next are one line to the shell: that is refused too.

The answer is one JSON object on stdout. A refusal is one sentence on
stderr and exit 2. The sentence says what was found and never how to
repair it: changing the hooks alone, on a computer encrypted another way,
is what would stop it from starting.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from functools import cmp_to_key
from typing import NamedTuple, NoReturn

REQUIRED = ("systemd", "block", "sd-encrypt", "filesystems")
SKIP_HOOKS = ("-S", "--skiphooks")
UNCHANGED = ("nothing about how this computer starts was changed, and Custosphera "
             "supports a disk prepared by its own installer.")
NOT_PLAIN = "is not a plain assignment, and this check does not run or guess what it reads"
FROM_VARIABLE = "from another variable, which this check does not guess"
LIMIT = 1 << 20

TARGET = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(\+?)=")
# Characters that mean only themselves outside quotes. No ~ (a home
# directory), no * ? [ (a pattern), no { (a list), no \ (the next character).
BARE = re.compile(r"[A-Za-z0-9_./:@%+,=-]+")
IN_DOUBLE_QUOTES = re.compile(r'[^"\\$`]*')
REFERENCE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})")
SUFFIXES = re.compile(rb"(?:\.[A-Za-z~][A-Za-z0-9~]*)*")
END_OF_WORD = ("", " ", "\t", "\n")
PRESET_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MIXED = "a string and an array in turn, which this check does not guess"


class HooksError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise HooksError(message)


def shown(text: str) -> str:
    """A path or a word on one line, whatever bytes it holds."""
    return text.encode("unicode_escape").decode("ascii")


def listed(words: list[str] | tuple[str, ...]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


class Assignment(NamedTuple):
    name: str
    append: bool
    array: bool
    words: list[str]
    line: int
    literal: bool


class Reader:
    """The assignments of one file, or a refusal at the first other thing."""

    def __init__(self, text: str, where: str) -> None:
        self.text = text
        self.where = where
        self.position = 0
        self.line = 1

    def refuse(self, line: int) -> NoReturn:
        raise HooksError(f"{self.where}:{line} {NOT_PLAIN}")

    def peek(self) -> str:
        return self.text[self.position:self.position + 1]

    def skip_blank(self, line_breaks: bool) -> None:
        while True:
            character = self.peek()
            if character in (" ", "\t"):
                self.position += 1
            elif character == "\n" and line_breaks:
                self.position += 1
                self.line += 1
            elif character == "#":
                end = self.text.find("\n", self.position)
                self.position = len(self.text) if end < 0 else end
            else:
                return

    def take(self, piece: str, end: int) -> str:
        self.line += piece.count("\n")
        self.position = end
        return piece

    def word(self, started: int) -> tuple[str, bool]:
        """Literal text up to the next thing that is not; False when it read a variable."""
        pieces: list[str] = []
        literal = True
        while True:
            character = self.peek()
            if character == "'":
                end = self.text.find("'", self.position + 1)
                if end < 0:
                    self.refuse(started)
                pieces.append(self.take(self.text[self.position + 1:end], end + 1))
            elif character == '"':
                self.position += 1
                while True:
                    inside = IN_DOUBLE_QUOTES.match(self.text, self.position)
                    assert inside is not None
                    pieces.append(self.take(inside.group(), inside.end()))
                    if self.peek() == '"':
                        self.position += 1
                        break
                    reference = REFERENCE.match(self.text, self.position)
                    if reference is None:
                        self.refuse(started)
                    literal = False
                    self.position = reference.end()
            else:
                match = BARE.match(self.text, self.position) or REFERENCE.match(self.text, self.position)
                if match is None:
                    return "".join(pieces), literal
                if match.re is BARE:
                    pieces.append(match.group())
                else:
                    literal = False
                self.position = match.end()

    def assignment(self) -> Assignment:
        started = self.line
        target = TARGET.match(self.text, self.position)
        if target is None:
            self.refuse(started)
        self.position = target.end()
        literal = True
        array = self.peek() == "("
        if array:
            self.position += 1
            words = []
            while True:
                self.skip_blank(line_breaks=True)
                if self.peek() == ")":
                    self.position += 1
                    break
                before = self.position
                value, plain = self.word(started)
                if self.position == before or self.peek() not in (" ", "\t", "\n", ")"):
                    self.refuse(started)
                words.append(value)
                literal = literal and plain
        else:
            value, literal = self.word(started)
            words = [value]
        if self.peek() not in END_OF_WORD:
            self.refuse(started)
        return Assignment(target.group(1), target.group(2) == "+", array, words, started, literal)

    def assignments(self) -> list[Assignment]:
        found: list[Assignment] = []
        while True:
            self.skip_blank(line_breaks=True)
            if self.position >= len(self.text):
                return found
            found.append(self.assignment())
            self.skip_blank(line_breaks=False)
            while self.peek() not in ("", "\n"):
                found.append(self.assignment())
                self.skip_blank(line_breaks=False)


def read(path: str) -> str:
    """A regular file's text. A pipe or a device is refused without waiting on it."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise HooksError(f"{shown(path)} cannot be read ({exc.strerror})") from exc
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise HooksError(f"{shown(path)} is not a regular file")
        with os.fdopen(descriptor, "rb") as stream:
            data = stream.read(LIMIT + 1)
    except OSError as exc:
        raise HooksError(f"{shown(path)} cannot be read ({exc.strerror})") from exc
    require(len(data) <= LIMIT, f"{shown(path)} is larger than this check reads")
    require(b"\0" not in data, f"{shown(path)} holds a NUL byte, which this check does not guess")
    return data.decode("utf-8", "surrogateescape")


def order(name: bytes, position: int) -> int:
    if position == len(name):
        return -1
    byte = name[position:position + 1]
    if byte.isdigit():
        return 0
    if byte.isalpha():
        return name[position]
    return -2 if byte == b"~" else name[position] + 256


def compare_parts(first: bytes, second: bytes) -> int:
    """Text by bytes, with ~ first and letters before the rest; runs of digits by value."""
    i = j = 0
    while i < len(first) or j < len(second):
        while ((i < len(first) and not first[i:i + 1].isdigit())
               or (j < len(second) and not second[j:j + 1].isdigit())):
            difference = order(first, i) - order(second, j)
            if difference:
                return difference
            i += 1
            j += 1
        while first[i:i + 1] == b"0":
            i += 1
        while second[j:j + 1] == b"0":
            j += 1
        difference = 0
        while first[i:i + 1].isdigit() and second[j:j + 1].isdigit():
            difference = difference or first[i] - second[j]
            i += 1
            j += 1
        if first[i:i + 1].isdigit():
            return 1
        if second[j:j + 1].isdigit():
            return -1
        if difference:
            return difference
    return 0


def without_suffixes(name: bytes) -> bytes:
    """The name less its longest run of .suffix endings, never less than one byte."""
    for length in range(1, len(name) + 1):
        if SUFFIXES.fullmatch(name, length):
            return name[:length]
    return name


def compare_versions(first: str, second: str) -> int:
    """The order of GNU `sort -V` for names that are not . or ..; 0 is a tie.

    Hidden names first, then the names less their suffixes, then the whole
    names. tests/vfio_boot_hooks_contract.py holds it to the sort installed.
    """
    a, b = os.fsencode(first), os.fsencode(second)
    if a.startswith(b".") != b.startswith(b"."):
        return -1 if a.startswith(b".") else 1
    return compare_parts(without_suffixes(a), without_suffixes(b)) or compare_parts(a, b)


def pending_drop_ins(arguments: list[str]) -> dict[str, str]:
    pending: dict[str, str] = {}
    for argument in arguments:
        name, separator, source = argument.partition("=")
        require(separator == "=" and source != "" and name.endswith(".conf") and "/" not in name
                and name not in pending,
                f"--pending {shown(argument)} is not one NAME.conf=FILE")
        pending[name] = source
    return pending


def configuration(config: str, pending: dict[str, str]) -> list[tuple[str, str]]:
    """(installed path, path to read) of the main file and its drop-ins, in mkinitcpio's order."""
    directory = config + ".d"
    try:
        installed = os.listdir(directory)
    except FileNotFoundError:
        installed = []
    except OSError as exc:
        raise HooksError(f"{shown(directory)} cannot be listed ({exc.strerror})") from exc
    names = sorted({name for name in installed if name.endswith(".conf")} | set(pending),
                   key=cmp_to_key(compare_versions))
    for first, second in zip(names, names[1:]):
        require(compare_versions(first, second) != 0,
                f"{shown(directory)} holds {shown(first)} and {shown(second)}, names that the order "
                "mkinitcpio reads them in cannot tell apart, so it would read only one of them")
    drop_ins = [os.path.join(directory, name) for name in names]
    return [(config, config)] + [(path, pending.get(name, path)) for name, path in zip(names, drop_ins)]


def effective_hooks(files: list[tuple[str, str]]) -> tuple[list[str], str]:
    """The hooks after every file, as bash and mkinitcpio would leave them, and where they were last set."""
    kind = ""
    words: list[str] = []
    text = ""
    where = ""
    texts = [read(path) for _, path in files]
    for (_, path), following, content in zip(files, [path for _, path in files[1:]], texts):
        # mkinitcpio sources the files joined end to end. A last line without
        # its line break takes the first line of the next file with it: a
        # comment swallows it, an assignment becomes the setting of a command.
        require(content == "" or content.endswith("\n"),
                f"{shown(path)} does not end with a line break, so mkinitcpio, which joins the files, "
                f"would read its last line and the first line of {shown(following)} as one")
    for (_, path), content in zip(files, texts):
        for assignment in Reader(content, shown(path)).assignments():
            if assignment.name != "HOOKS":
                continue
            where = f"{shown(path)}:{assignment.line}"
            require(assignment.literal, f"{where} sets HOOKS {FROM_VARIABLE}")
            # A new array replaces whatever was there. Every other mix is one
            # bash allows and nobody means: a string given to an array goes
            # into its first element, an array added to a string keeps the
            # string as one hook.
            require((assignment.array and not assignment.append)
                    or kind in ("", "array" if assignment.array else "string"),
                    f"{where} gives HOOKS a string and an array in turn, which this check does not guess")
            if assignment.array:
                kind, words = "array", (words if assignment.append else []) + assignment.words
            else:
                kind, text = "string", (text if assignment.append else "") + assignment.words[0]
    require(kind != "", f"{shown(files[0][0])} and its drop-ins set no HOOKS")
    if kind == "string":
        # mkinitcpio splits a string at spaces only, and reads its first line.
        require("\n" not in text and "\t" not in text,
                f"{where} leaves HOOKS a string with a tab or a line break, which this check does not guess")
        words = [word for word in text.split(" ") if word]
    return words, where


def written_files(path: str, assignments: list[Assignment]) -> list[str]:
    """Collect outputs for active names only, using the same preset data as the hooks check."""
    by_name: dict[str, list[Assignment]] = {}
    for assignment in assignments:
        by_name.setdefault(assignment.name, []).append(assignment)

    def value_of(key: str) -> Assignment | None:
        value = None
        for change in by_name.get(key, []):
            # A scalar assigned to an array replaces only its first element.
            # Refuse that mix just as for HOOKS, even without +=.
            if value is not None and not (change.array and not change.append):
                require(value.array == change.array, f"{shown(path)}:{change.line} gives {key} {MIXED}")
            if change.append and value is not None:
                words = (value.words + change.words if change.array
                         else [value.words[0] + change.words[0]])
                change = change._replace(words=words, literal=value.literal and change.literal)
            value = change
        return value

    presets = value_of("PRESETS")
    if presets is None:
        return []
    where = f"{shown(path)}:{presets.line}"
    require(presets.literal, f"{where} sets PRESETS {FROM_VARIABLE}")
    files: list[str] = []
    for name in presets.words:
        require(PRESET_NAME.fullmatch(name) is not None,
                f"{where} has {shown(name)} in PRESETS, which is not a plain word")
        # A NAME_uki that is set, even to nothing, hides the older NAME_efi_image.
        uki = value_of(f"{name}_uki") or value_of(f"{name}_efi_image")
        for value in (value_of(f"{name}_image"), uki):
            if value is None:
                continue
            source = f"{shown(path)}:{value.line}"
            require(not value.array,
                    f"{source} names a file mkinitcpio writes as an array, which this check does not guess")
            require(value.literal, f"{source} names a file mkinitcpio writes {FROM_VARIABLE}")
            if value.words[0] == "":
                continue
            require(value.words[0].startswith("/"),
                    f"{source} names a file mkinitcpio writes, {shown(value.words[0])}, by a path that "
                    "does not start at /, so where it is depends on where mkinitcpio is run")
            files.append(value.words[0])
    return files


def check_presets(directory: str, *, include_images: bool) -> tuple[list[str], list[str]]:
    """The presets `mkinitcpio -P` reads and the files it writes from them."""
    if include_images:
        require(not os.path.islink(directory), f"{shown(directory)} is redirected")
    try:
        names = os.listdir(directory)
    except OSError as exc:
        raise HooksError(f"{shown(directory)} cannot be listed ({exc.strerror})") from exc
    # The shell pattern mkinitcpio uses, *.preset, leaves hidden files out.
    presets = sorted(os.path.join(directory, name) for name in names
                     if name.endswith(".preset") and not name.startswith("."))
    require(bool(presets), f"{shown(directory)} holds no preset, so mkinitcpio would build no initramfs")
    images: list[str] = []
    for path in presets:
        if include_images:
            require(not os.path.islink(path), f"{shown(path)} is redirected")
        assignments = Reader(read(path), shown(path)).assignments()
        for assignment in assignments:
            where = f"{shown(path)}:{assignment.line}"
            if assignment.name.endswith("_config"):
                require(assignment.literal, f"{where} sets the preset's configuration {FROM_VARIABLE}")
                named = [word for word in assignment.words if word]
                require(not named,
                        f"{where} gives the preset a configuration of its own, {shown(' '.join(named))}: "
                        "mkinitcpio would read that file alone, without the drop-ins")
            elif assignment.name.endswith("_options"):
                require(assignment.literal, f"{where} sets the preset's options {FROM_VARIABLE}")
                options = assignment.words if assignment.array else assignment.words[0].split(" ")
                options = [] if options == [""] else options
                pairs = list(zip(options[::2], options[1::2]))
                require(len(options) % 2 == 0 and all(flag in SKIP_HOOKS and hooks for flag, hooks in pairs),
                        f"{where} passes mkinitcpio options that this check does not read, "
                        f"{shown(' '.join(options))}")
                skipped = {hook for _, hooks in pairs for hook in hooks.split(",")}
                dropped = [hook for hook in REQUIRED if hook in skipped]
                if dropped:
                    raise HooksError(f"{where} has mkinitcpio leave out {listed(dropped)}, "
                                     "which the boot entries need to open the disk")
        if include_images:
            images.extend(written_files(path, assignments))
    if include_images:
        require(bool(images), f"the presets of {shown(directory)} name no file for mkinitcpio to write, "
                "so it would build no initramfs")
    return presets, list(dict.fromkeys(images))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].replace("\n", " "))
    parser.add_argument("--config", required=True, help="mkinitcpio's main file, /etc/mkinitcpio.conf")
    parser.add_argument("--presets", required=True, help="mkinitcpio's presets, /etc/mkinitcpio.d")
    parser.add_argument("--images", action="store_true", help="list the image paths the presets build")
    parser.add_argument("--pending", action="append", default=[], metavar="NAME=FILE",
                        help="read FILE as the drop-in NAME: it is about to be installed")
    args = parser.parse_args(argv)
    try:
        pending = pending_drop_ins(args.pending)
        files = configuration(args.config, pending)
        hooks, where = effective_hooks(files)
        missing = [hook for hook in REQUIRED if hook not in hooks]
        if missing:
            raise HooksError(
                f"HOOKS, last set at {where}, is ({shown(' '.join(hooks))}), without {listed(missing)}: "
                "the boot entries would open the disk with rd.luks.name, which only an initramfs with "
                f"{listed(REQUIRED)} obeys")
        presets, images = check_presets(args.presets, include_images=args.images)
    except HooksError as exc:
        print(f"initramfs_hooks: {exc}; {UNCHANGED}", file=sys.stderr)
        return 2
    print(json.dumps({
        "hooks": hooks,
        "set_at": where,
        "configuration": [installed for installed, _ in files],
        "pending": {installed: source for installed, source in files if installed != source},
        "presets": presets,
        **({"images": images} if args.images else {}),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
