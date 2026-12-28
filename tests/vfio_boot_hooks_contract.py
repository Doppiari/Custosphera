#!/usr/bin/env python3
"""vfio_boot refuses a computer whose start could not open its disk.

The boot entries carry rd.luks.name=<UUID>=cryptroot. Only the sd-encrypt
hook of a systemd initramfs reads it; the older encrypt hook reads
cryptdevice= and ignores it. The installer writes the hooks that read it
(configure_system in bootstrap/installer), but the role never looked: an
Arch encrypted another way got a default entry that leaves its disk closed.

The role now runs tools/initramfs_hooks.py before its first write, in check
mode too. The tool reads what mkinitcpio would read, as data: the main file,
its drop-ins in the order of `sort -V`, the drop-in the role is about to
install in place of the installed one, and the presets.

This contract builds each configuration in a temporary directory and runs
the tool on it, compares the order of the drop-ins with GNU sort where that
is the sort installed, and runs the role's real task under Ansible, in the
place it has in the role, with every other task of the role replaced by a
stand-in of the same name that only reports. No boot file, initramfs
setting or probe of the host can run from here.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

from ci_verify_parity_contract import UniqueKeyLoader
from vfio_boot_esp_mode_contract import CALLBACK, child_environment

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/vfio_boot"
TOOL = ROOT / "tools/initramfs_hooks.py"
INSTALLER = ROOT / "bootstrap/installer"
DROP_IN = ROLE / "files/10-vfio.conf"
DROP_IN_NAME = "10-vfio.conf"
REQUIRED = ("systemd", "block", "sd-encrypt", "filesystems")
PREFIX = "initramfs_hooks: "
UNCHANGED = ("; nothing about how this computer starts was changed, and Custosphera "
             "supports a disk prepared by its own installer.")
# A refusal describes. Repairing the hooks by hand on a computer encrypted
# another way is what would stop it from starting.
ADVICE = re.compile(r"\b(add|append|change|convert|edit|fix|insert|replace|repair|should|try)\b")

TASK_NAME = "Refuse an initramfs that cannot open the disk from these entries"
TASK_ARGV = ["{{ vfio_boot_python_bin }}", "{{ vfio_boot_hooks_tool }}",
             "--config", "{{ vfio_boot_mkinitcpio_config }}",
             "--presets", "{{ vfio_boot_mkinitcpio_presets }}", "--images",
             "--pending", DROP_IN_NAME + "={{ vfio_boot_initramfs_drop_in }}"]
GUARD_NAME = "Verify the isolated fixture before the role's task"
# What a task may be and still write nothing: these modules, and a command
# that says it never changes. Every other task of the role is a writer.
READ_ONLY = frozenset({"ansible.builtin.stat", "ansible.builtin.assert", "ansible.builtin.set_fact"})

# A main file as mkinitcpio ships one: the hooks of an unencrypted disk, and
# examples that are only comments. The installer replaces the HOOKS line.
STOCK_MAIN = """# vim:set ft=sh:
MODULES=()
BINARIES=()
FILES=()

# Examples, which are comments and set nothing:
#    HOOKS=(base)
#    HOOKS=(base udev microcode modconf keyboard keymap consolefont block mdadm_udev encrypt filesystems fsck)
HOOKS=(base udev autodetect microcode modconf kms keyboard keymap consolefont block filesystems fsck)

#COMPRESSION="zstd"
#COMPRESSION_OPTIONS=()
#MODULES_DECOMPRESS="no"
"""
PRESET = """# The preset of the hardened kernel: one image, no configuration of its own.

#ALL_config="/etc/mkinitcpio.conf"
ALL_kver="/boot/vmlinuz-linux-hardened"

PRESETS=('default')

#default_config="/etc/mkinitcpio.conf"
default_image="/boot/initramfs-linux-hardened.img"
#default_options="--splash /usr/share/systemd/bootctl/splash-arch.bmp"
"""
UDEV_ENCRYPT = ("base udev autodetect microcode modconf kms keyboard keymap consolefont "
                "block encrypt filesystems fsck")
# What mkinitcpio does with a sourced configuration (arrayize_config in its
# functions file): a HOOKS that is a string becomes an array, split at spaces.
BASH_READS_HOOKS = ('. "$1"; set -f; [[ ${HOOKS@a} != *a* ]] && IFS=" " read -r -a HOOKS <<<"$HOOKS"; '
                    'printf "%s\\0" "${HOOKS[@]}"')
# Version order, as GNU coreutils 9.11 gives it for these names (`sort -zV`
# under LC_ALL=C.UTF-8, the command mkinitcpio 42 runs).
VERSION_ORDER = [".hidden.conf", "1.0.conf", "1.2~rc.conf", "1.2.conf", "2-b.conf", "5.conf", "05a.conf",
                 "9-x.conf", "09.5.conf", "10.conf", "10.conf.conf", "10-vfio.conf", "10-x.conf",
                 "99-z.conf", "100.conf", "A.conf", "Z.conf", "a~.conf", "a.conf", "a1.conf", "a02.conf",
                 "a10.conf", "a b.conf", "a+.conf", "a-.conf", "b.conf", "x.conf.conf", "x.y.conf",
                 "#x.conf", "_u.conf", "\u00e9.conf"]
# Pairs that order cannot tell apart: `sort -zVu` keeps one, the first it meets.
VERSION_TIES = [("01-x.conf", "1-x.conf"), ("1.0.conf", "1.00.conf"), ("a007.conf", "a7.conf")]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"vfio_boot hooks contract: {message}")


def installer_hooks() -> str:
    """The hooks the installer writes, and that it writes them the way this fixture does."""
    text = INSTALLER.read_text(encoding="utf-8")
    functions = re.findall(r"^configure_system\(\) \{\n(.*?)^\}\n", text, re.M | re.S)
    require(len(functions) == 1, "bootstrap/installer no longer has one configure_system")
    body = functions[0]
    declared = re.findall(r'^\tlocal hooks="([a-z0-9 -]+)"$', body, re.M)
    require(len(declared) == 1, "configure_system no longer declares the hooks once, as plain words")
    edits = [line.strip() for line in body.splitlines() if "HOOKS=" in line and "DRY-RUN" not in line]
    require(edits == ['sed -i "s/^HOOKS=.*/HOOKS=($hooks)/" "$MOUNT_ROOT/etc/mkinitcpio.conf" \\'],
            f"configure_system no longer replaces the HOOKS line of the main file: {edits!r}")
    return declared[0]


def main_file(hooks: str | None) -> str:
    """The installer's own edit, `s/^HOOKS=.*/HOOKS=(...)/`, on the stock file."""
    if hooks is None:
        return re.sub(r"^HOOKS=.*\n", "", STOCK_MAIN, flags=re.M)
    edited, count = re.subn(r"^HOOKS=.*", f"HOOKS=({hooks})", STOCK_MAIN, flags=re.M)
    require(count == 1, "the stock main file of this contract does not have one HOOKS line")
    return edited


class Tree:
    """One /etc of mkinitcpio in a temporary directory."""

    def __init__(self, root: Path, main: str | None, drop_ins: dict[str, str] | None = None,
                 presets: dict[str, str] | None = None) -> None:
        self.config = root / "etc/mkinitcpio.conf"
        self.drop_ins = root / "etc/mkinitcpio.conf.d"
        self.presets = root / "etc/mkinitcpio.d"
        self.drop_ins.mkdir(parents=True)
        self.presets.mkdir()
        if main is not None:
            self.config.write_text(main, encoding="utf-8")
        for name, text in (drop_ins or {}).items():
            (self.drop_ins / name).write_text(text, encoding="utf-8")
        for name, text in ({"linux-hardened.preset": PRESET} if presets is None else presets).items():
            (self.presets / name).write_text(text, encoding="utf-8")

    def argv(self, pending: bool = True) -> list[str]:
        argv = ["--config", str(self.config), "--presets", str(self.presets)]
        return [*argv, "--pending", f"{DROP_IN_NAME}={DROP_IN}"] if pending else argv


def run_tool(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(TOOL), *arguments], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60, check=False)


def accepted(tree: Tree, case: str, pending: bool = True) -> dict[str, Any]:
    result = run_tool(tree.argv(pending))
    require(result.returncode == 0 and result.stderr == "",
            f"{case}: refused, rc={result.returncode} stderr={result.stderr!r}")
    answer = json.loads(result.stdout)
    require(isinstance(answer, dict) and set(answer) == {"hooks", "set_at", "configuration",
                                                         "pending", "presets"},
            f"{case}: the answer is not the five expected keys: {answer!r}")
    require(all(hook in answer["hooks"] for hook in REQUIRED),
            f"{case}: accepted without {REQUIRED}: {answer['hooks']!r}")
    return answer


def refused(tree: Tree, case: str, *reasons: str, pending: bool = True) -> str:
    result = run_tool(tree.argv(pending))
    details = f"{case}: rc={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
    require(result.returncode == 2, f"not refused with exit 2, {details}")
    require(result.stdout == "", f"an answer was printed with a refusal, {details}")
    require("Traceback (most recent call last):" not in result.stderr, f"a traceback, {details}")
    sentence = result.stderr
    require(sentence.startswith(PREFIX) and sentence.endswith(UNCHANGED + "\n")
            and sentence.count("\n") == 1,
            f"the refusal is not one sentence that says nothing was changed, {details}")
    found = sentence[len(PREFIX):-len(UNCHANGED) - 1]
    require(found.strip() != "", f"the refusal does not say what was found, {details}")
    for reason in reasons:
        require(reason in found, f"the refusal does not say {reason!r}, {details}")
    advice = ADVICE.search(sentence.lower())
    require(advice is None, f"the refusal gives advice ({advice.group() if advice else ''}), {details}")
    return found


def shell_hooks(workspace: Path, answer: dict[str, Any]) -> list[str]:
    """What bash leaves in HOOKS after the files the tool read, joined as mkinitcpio joins them.

    Only for files this contract wrote: the shell runs what it sources.
    """
    bash = shutil.which("bash")
    require(bash is not None, "bash is required to compare what the tool reads with what the shell reads")
    joined = workspace / "joined.conf"
    joined.write_bytes(b"".join(Path(answer["pending"].get(path, path)).read_bytes()
                                for path in answer["configuration"]))
    shell = subprocess.run([bash, "--norc", "--noprofile", "-c", BASH_READS_HOOKS, "bash", str(joined)],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                           env={"PATH": os.defpath}, check=True)
    return shell.stdout.split("\0")[:-1]


def check_accepted(workspace: Path, hooks: str) -> None:
    good = main_file(hooks)
    drop_in = DROP_IN.read_text(encoding="utf-8")

    # Contract 1: the first laptop.
    tree = Tree(workspace / "first-laptop", good, {DROP_IN_NAME: drop_in})
    answer = accepted(tree, "the first laptop")
    installed = str(tree.drop_ins / DROP_IN_NAME)
    line = good.splitlines().index(f"HOOKS=({hooks})") + 1
    require(answer == {"hooks": hooks.split(), "set_at": f"{tree.config}:{line}",
                       "configuration": [str(tree.config), installed],
                       "pending": {installed: str(DROP_IN)},
                       "presets": [str(tree.presets / "linux-hardened.preset")]},
            f"the first laptop: unexpected answer {answer!r}")
    print("first laptop: " + json.dumps(answer, sort_keys=True).replace(str(workspace), "<fixture>")
          .replace(str(ROOT), "<repository>"))

    fresh = accepted(Tree(workspace / "fresh", good), "a new installation, before the drop-in exists")
    require(fresh["hooks"] == hooks.split() and len(fresh["configuration"]) == 2,
            f"a new installation does not count the drop-in about to be installed: {fresh!r}")

    # Contract 3: the last one wins, in mkinitcpio's order.
    tree = Tree(workspace / "good-drop-in", main_file(UDEV_ENCRYPT), {"20-hooks.conf": f"HOOKS=({hooks})\n"})
    answer = accepted(tree, "a bad main file with a good drop-in")
    require(answer["set_at"] == f"{tree.drop_ins / '20-hooks.conf'}:1",
            f"the hooks are not said to come from the drop-in: {answer!r}")
    tree = Tree(workspace / "nine-then-ten", good, {"9-x.conf": f"HOOKS=({UDEV_ENCRYPT})\n",
                                                    "10-x.conf": f"HOOKS=({hooks})\n"})
    answer = accepted(tree, "9-x.conf bad, 10-x.conf good")
    require(answer["configuration"] == [str(tree.config), *(str(tree.drop_ins / name) for name in
                                                            ("9-x.conf", "10-vfio.conf", "10-x.conf"))],
            f"9-x.conf is not read before 10-x.conf: {answer['configuration']!r}")

    # What a plain assignment may look like.
    shapes = {
        "an array over several lines": "HOOKS=(base systemd # the first two\n\tautodetect\n  block\n"
                                       "  'sd-encrypt' \"filesystems\"\n)  # done\n",
        "a string": 'HOOKS="base systemd block sd-encrypt filesystems"\n',
        "a string that grows": "HOOKS='base systemd block'\nHOOKS+=' sd-encrypt filesystems'\n",
        "an array that grows": "HOOKS=(base systemd block)\nHOOKS+=(sd-encrypt filesystems)\n",
        "an array after a string": 'HOOKS="base udev encrypt"\nHOOKS=(systemd block sd-encrypt filesystems)\n',
        "an empty string that grows": "HOOKS=\nHOOKS+=systemd\nHOOKS+=' block sd-encrypt  filesystems '\n",
        "two assignments on a line": "MODULES=(a) HOOKS=(systemd block sd-encrypt filesystems)\n",
        "another variable read from a variable": 'FILES=("$extra/file" ${more})\nKEEP=$extra\n'
                                                 "HOOKS=(systemd block sd-encrypt filesystems)\n",
    }
    for index, (case, text) in enumerate(shapes.items()):
        tree = Tree(workspace / f"shape-{index}", "MODULES=()\n" + text)
        answer = accepted(tree, case)
        require(answer["hooks"] == shell_hooks(workspace, answer),
                f"{case}: the tool reads {answer['hooks']!r}, bash {shell_hooks(workspace, answer)!r}")
        require([hook for hook in answer["hooks"] if hook not in ("base", "autodetect")] == list(REQUIRED),
                f"{case}: read as {answer['hooks']!r}")
    # The last file may end without a line break: nothing follows it.
    tree = Tree(workspace / "last-file", main_file(UDEV_ENCRYPT),
                {"99-last.conf": "HOOKS=(systemd block sd-encrypt filesystems)"})
    answer = accepted(tree, "no line break at the end of the last file")
    require(answer["hooks"] == list(REQUIRED) == shell_hooks(workspace, answer),
            f"the last file without a line break is read as {answer['hooks']!r}")
    answer = accepted(Tree(workspace / "grows-in-a-drop-in", good, {"30-more.conf": "HOOKS+=(lvm2)\n"}),
                      "a drop-in that adds a hook")
    require(answer["hooks"] == [*hooks.split(), "lvm2"], f"+= in a drop-in read as {answer['hooks']!r}")

    presets = {
        "a fallback image without autodetect": PRESET + "PRESETS=('default' 'fallback')\n"
        'fallback_image="/boot/initramfs-linux-hardened-fallback.img"\nfallback_options="-S autodetect"\n',
        "skipped hooks as an array": PRESET + "default_options=(--skiphooks autodetect,kms -S fsck)\n",
        "an empty configuration and empty options": PRESET + 'ALL_config=""\ndefault_config=\n'
                                                    "default_options=()\nfallback_options=''\n",
        "an image named from a variable": PRESET + 'ESP="/efi"\ndefault_uki="${ESP}/EFI/Linux/arch.efi"\n',
    }
    for index, (case, text) in enumerate(presets.items()):
        accepted(Tree(workspace / f"preset-{index}", good, presets={"linux-hardened.preset": text}), case)
    two = accepted(Tree(workspace / "two-presets", good, presets={"linux.preset": PRESET, "linux-lts.preset": PRESET,
                                                                  ".hidden.preset": 'ALL_config="/x"\n',
                                                                  "notes.txt": "not a preset\n"}),
                   "two presets, a hidden one and another file")
    require([Path(path).name for path in two["presets"]] == ["linux-lts.preset", "linux.preset"],
            f"the presets read are not the ones `mkinitcpio -P` takes: {two['presets']!r}")


def check_refused(workspace: Path, hooks: str) -> None:
    good = main_file(hooks)

    def without(*missing: str) -> str:
        return " ".join(hook for hook in hooks.split() if hook not in missing)

    # Contract 2, one case each.
    refused(Tree(workspace / "udev-encrypt", main_file(UDEV_ENCRYPT)), "udev with encrypt",
            f"({UDEV_ENCRYPT}), without systemd and sd-encrypt: ", "mkinitcpio.conf:9")
    for index, hook in enumerate(REQUIRED):
        refused(Tree(workspace / f"without-{index}", main_file(without(hook))), f"no {hook}",
                f"({without(hook)}), without {hook}: ")
    refused(Tree(workspace / "udev-sd-encrypt", main_file(hooks.replace("systemd", "udev"))),
            "udev in the place of systemd", "), without systemd: ")
    refused(Tree(workspace / "systemd-encrypt", main_file(hooks.replace("sd-encrypt", "encrypt"))),
            "encrypt in the place of sd-encrypt", " encrypt filesystems fsck), without sd-encrypt: ")
    tree = Tree(workspace / "bad-drop-in", good, {"20-hooks.conf": f"# another way\nHOOKS=({UDEV_ENCRYPT})\n"})
    refused(tree, "a good main file replaced by a bad drop-in", f"{tree.drop_ins / '20-hooks.conf'}:2",
            "without systemd and sd-encrypt: ")
    refused(Tree(workspace / "no-hooks", main_file(None)), "no HOOKS", "set no HOOKS")
    # mkinitcpio joins the files: a last line without its line break takes
    # the first line of the next file with it.
    tree = Tree(workspace / "joined-comment", main_file(UDEV_ENCRYPT) + "# the end",
                {"20-hooks.conf": f"HOOKS=({hooks})\n"})
    refused(tree, "a main file that ends in a comment without a line break", f"{tree.config} does not end",
            "10-vfio.conf as one")
    tree = Tree(workspace / "joined-hooks", good[:good.index(f"HOOKS=({hooks})")] + f"HOOKS=({hooks})")
    refused(tree, "a HOOKS line without its line break before the role's drop-in", f"{tree.config} does not end")
    tree = Tree(workspace / "joined-drop-in", good, {"20-x.conf": "MODULES+=(x)", "30-y.conf": f"HOOKS=({hooks})\n"})
    refused(tree, "a drop-in without a line break before another", "20-x.conf does not end", "30-y.conf as one")
    tree = Tree(workspace / "nul", good.replace("# vim", "# \0vim"))
    refused(tree, "a NUL byte in a comment", "holds a NUL byte")
    refused(Tree(workspace / "empty-hooks", main_file("")), "empty HOOKS",
            "(), without systemd, block, sd-encrypt and filesystems: ")
    refused(Tree(workspace / "ten-then-nine", good, {"9-x.conf": f"HOOKS=({hooks})\n",
                                                     "10-x.conf": f"HOOKS=({UDEV_ENCRYPT})\n"}),
            "9-x.conf good, 10-x.conf bad", "10-x.conf:1")

    # Unreadable inputs. Permissions do not stop root, so the cases that
    # every user meets are the ones that are not readable regular files.
    tree = Tree(workspace / "missing-main", None)
    refused(tree, "no main file", f"{tree.config} cannot be read")
    tree = Tree(workspace / "dangling", good)
    (tree.drop_ins / "20-gone.conf").symlink_to(workspace / "nowhere")
    refused(tree, "a drop-in that is a link to nothing", "20-gone.conf cannot be read")
    tree = Tree(workspace / "directory", good)
    (tree.drop_ins / "20-dir.conf").mkdir()
    refused(tree, "a drop-in that is a directory", "20-dir.conf is not a regular file")
    tree = Tree(workspace / "masked", good)
    (tree.drop_ins / "20-masked.conf").symlink_to("/dev/null")
    refused(tree, "a drop-in that is a link to /dev/null", "20-masked.conf is not a regular file")
    tree = Tree(workspace / "fifo", good)
    os.mkfifo(tree.drop_ins / "20-pipe.conf")
    refused(tree, "a drop-in that is a pipe", "20-pipe.conf is not a regular file")
    tree = Tree(workspace / "preset-directory", good)
    (tree.presets / "other.preset").mkdir()
    refused(tree, "a preset that is a directory", "other.preset is not a regular file")
    tree = Tree(workspace / "no-preset-directory", good)
    shutil.rmtree(tree.presets)
    refused(tree, "no preset directory", f"{tree.presets} cannot be listed")
    refused(Tree(workspace / "no-preset", good, presets={}), "no preset", "holds no preset")
    tree = Tree(workspace / "large", good + "#" * (1 << 20) + "\n")
    refused(tree, "a main file larger than a megabyte", "larger than")
    if os.geteuid() == 0:
        print("unreadable by permission: not run as root, who reads every file")
    else:
        for index, name in enumerate(("main", "drop-in", "preset")):
            tree = Tree(workspace / f"denied-{index}", good, {"20-x.conf": "MODULES+=(x)\n"})
            target = {"main": tree.config, "drop-in": tree.drop_ins / "20-x.conf",
                      "preset": tree.presets / "linux-hardened.preset"}[name]
            target.chmod(0)
            refused(tree, f"a {name} file without read permission", f"{target} cannot be read")
        tree = Tree(workspace / "denied-directory", good)
        tree.drop_ins.chmod(0)
        try:
            refused(tree, "a drop-in directory without read permission", f"{tree.drop_ins} cannot be listed")
        finally:
            tree.drop_ins.chmod(0o700)

    # A preset with a configuration of its own, whichever file it names.
    own = {
        "ALL_config": ('ALL_config="/etc/mkinitcpio.conf"\n', "/etc/mkinitcpio.conf"),
        "default_config": ("default_config='/etc/mkinitcpio-custom.conf'\n", "/etc/mkinitcpio-custom.conf"),
        "a preset that is not built": ("unused_config=/etc/other.conf\n", "/etc/other.conf"),
        "a configuration that grows": ('ALL_config=""\nALL_config+=/etc/x.conf\n', "/etc/x.conf"),
        "a configuration from a variable": ('ALL_config="$HOME/x.conf"\n', "another variable"),
        "-c in the options": ('default_options="-c /etc/other.conf"\n', "-c /etc/other.conf"),
        "--splash in the options": ('default_options="--splash /usr/share/x.bmp"\n', "does not read"),
        "a required hook skipped": ('fallback_options="-S autodetect,sd-encrypt"\n', "leave out sd-encrypt"),
        "a required hook skipped in an array": ("default_options=(-S autodetect --skiphooks block,systemd)\n",
                                               "leave out systemd and block"),
        "-S without its list": ("default_options=(-S)\n", "does not read"),
        "two spaces in the options": ('default_options="-S  autodetect"\n', "does not read"),
        "options from a variable": ('default_options="-S $skip"\n', "another variable"),
        "a command in a preset": ("source /etc/other.preset\n", "is not a plain assignment"),
    }
    for index, (case, (line, reason)) in enumerate(own.items()):
        tree = Tree(workspace / f"own-{index}", good, presets={"linux-hardened.preset": PRESET + line})
        refused(tree, case, reason, f"linux-hardened.preset:{PRESET.count(chr(10)) + line.count(chr(10))}")
    tree = Tree(workspace / "second-preset", good, presets={"linux.preset": PRESET,
                                                            "linux-lts.preset": PRESET + 'ALL_config="/x"\n'})
    refused(tree, "the second of two presets has a configuration", "linux-lts.preset")

    # Contract 2, the last case, and what else is not a plain assignment.
    not_plain = {
        "HOOKS with an expansion": ("HOOKS=(base $EXTRA systemd block sd-encrypt filesystems)\n", "another variable"),
        "HOOKS from an array": ('HOOKS=("${BASE[@]}" systemd block sd-encrypt filesystems)\n', "plain assignment"),
        "HOOKS from itself": ('HOOKS="$HOOKS sd-encrypt"\n', "another variable"),
        "HOOKS from a command": ("HOOKS+=($(echo sd-encrypt))\n", "plain assignment"),
        "a default expansion": ("X=${HOOKS:=udev}\n", "plain assignment"),
        "arithmetic": ("X=$((HOOKS=1))\n", "plain assignment"),
        "one element set": ("HOOKS[1]=udev\n", "plain assignment"),
        "an index in an array": ("HOOKS=([0]=udev)\n", "plain assignment"),
        "braces": ("HOOKS=(sd-{encrypt,vconsole})\n", "plain assignment"),
        "a pattern": ("HOOKS=(sd-*)\n", "plain assignment"),
        "a tilde": ("FILES=~/key\n", "plain assignment"),
        "a second command": ("MODULES=(); HOOKS=(udev)\n", "plain assignment"),
        "a command with a variable": ("X=1 eval 'HOOKS=(udev)'\n", "plain assignment"),
        "a sourced file": ("source /etc/more.conf\n", "plain assignment"),
        "a sourced file, with a dot": (". /etc/more.conf\n", "plain assignment"),
        "unset": ("unset HOOKS\n", "plain assignment"),
        "declare": ("declare -a HOOKS=(udev)\n", "plain assignment"),
        "a condition": ("if true; then HOOKS=(udev); fi\n", "plain assignment"),
        "a continued line": ("HOOKS=(base \\\n systemd)\n", "plain assignment"),
        "an escaped character": ("FILES=(a\\ b)\n", "plain assignment"),
        "an array that never ends": ("HOOKS=(base systemd\n", "plain assignment"),
        "a string that never ends": ('FILES="a\n', "plain assignment"),
        "text glued to an array": ("HOOKS=(base)x\n", "plain assignment"),
        "a carriage return": ("MODULES=()\r\n", "plain assignment"),
        "a string put on an array": ("HOOKS=udev\n", "a string and an array"),
        "a string added to an array": ("HOOKS+=' sd-encrypt'\n", "a string and an array"),
    }
    for index, (case, (line, reason)) in enumerate(not_plain.items()):
        tree = Tree(workspace / f"not-plain-{index}", good + line)
        refused(tree, case, reason, f"{tree.config}:{good.count(chr(10)) + 1}")
    refused(Tree(workspace / "array-on-string", 'HOOKS="base systemd"\nHOOKS+=(sd-encrypt)\n'),
            "an array added to a string", "a string and an array", "mkinitcpio.conf:2")
    refused(Tree(workspace / "string-lines", 'HOOKS="systemd block\nsd-encrypt filesystems"\n'),
            "a string over two lines", "a tab or a line break")

    # The drop-in the role installs replaces the installed one: hooks that
    # only the installed copy sets are about to be lost.
    tree = Tree(workspace / "installed-drop-in", main_file(UDEV_ENCRYPT), {DROP_IN_NAME: f"HOOKS=({hooks})\n"})
    refused(tree, "good hooks only in the drop-in the role replaces", "without systemd and sd-encrypt: ",
            "mkinitcpio.conf:9")
    accepted(tree, "the same files when nothing is about to be installed", pending=False)
    for index, pending in enumerate(("10-vfio.conf", "=x", "a/b.conf=x", "10-vfio.txt=x", f"../x.conf={DROP_IN}")):
        tree = Tree(workspace / f"pending-{index}", good)
        result = run_tool([*tree.argv(pending=False), "--pending", pending])
        require(result.returncode == 2 and result.stdout == "" and result.stderr.startswith(PREFIX),
                f"--pending {pending!r} is not refused: rc={result.returncode} {result.stderr!r}")
    tree = Tree(workspace / "pending-missing", good)
    result = run_tool([*tree.argv(pending=False), "--pending", f"{DROP_IN_NAME}={workspace / 'nowhere'}"])
    require(result.returncode == 2 and "cannot be read" in result.stderr,
            f"a drop-in to install that is missing is not refused: {result.stderr!r}")


def check_files_are_data(workspace: Path, hooks: str) -> None:
    """Contract 4: nothing a file says is run."""
    marker = workspace / "MARKER"
    attempts = {
        "a command in HOOKS": f"HOOKS=($(touch {marker}))\n",
        "backticks in HOOKS": f"HOOKS=(`touch {marker}`)\n",
        "a command in a string": f'HOOKS="$(touch {marker})"\n',
        "a command in the same shell": f"X=${{ touch {marker}; }}\n",
        "a command in another variable": f"FILES=($(touch {marker}))\n",
        "a command on its own line": f"touch {marker}\n",
        "a process substitution": f"FILES=(<(touch {marker}))\n",
        "a redirection": f"MODULES=() > {marker}\n",
    }
    for index, (case, line) in enumerate(attempts.items()):
        tree = Tree(workspace / f"data-{index}", main_file(hooks) + line)
        refused(tree, case, "plain assignment")
        tree = Tree(workspace / f"data-preset-{index}", main_file(hooks),
                    presets={"linux-hardened.preset": PRESET + line})
        refused(tree, case + ", in a preset", "plain assignment")
        require(not marker.exists(), f"{case}: the tool ran what the file says")


def check_order(workspace: Path, hooks: str) -> None:
    """Contract 3: the drop-ins in the order of `sort -V`, and no guess on a tie."""
    def content(name: str) -> str:
        return f"# {name}\n"

    tree = Tree(workspace / "order", main_file(hooks), {name: content(name) for name in VERSION_ORDER})
    order = [Path(path).name for path in accepted(tree, "the order of the drop-ins", pending=False)["configuration"][1:]]
    require(order == VERSION_ORDER, f"the drop-ins are not read in version order: {order!r}")
    require(sorted(VERSION_ORDER) != VERSION_ORDER, "the order fixture cannot tell version order from byte order")

    sort = shutil.which("sort")
    version = subprocess.run([sort, "--version"], capture_output=True, text=True, check=False).stdout if sort else ""
    if "GNU coreutils" not in version:
        print("drop-in order: the sort here is not GNU sort; compared with the order recorded from it")
    else:
        environment = {**os.environ, "LC_ALL": "C.UTF-8"}
        reference = subprocess.run([sort, "-zV"], input="\0".join(reversed(VERSION_ORDER)) + "\0",
                                   capture_output=True, text=True, env=environment, check=True)
        require(reference.stdout.split("\0")[:-1] == order,
                f"this computer's sort -V orders the drop-ins {reference.stdout.split(chr(0))!r}, the tool {order!r}")
        for first, second in VERSION_TIES:
            kept = subprocess.run([sort, "-zVu"], input=f"{first}\0{second}\0", capture_output=True,
                                  text=True, env=environment, check=True).stdout.split("\0")[:-1]
            require(kept == [first], f"sort -zVu no longer keeps only the first of {first} and {second}: {kept!r}")
        print(f"drop-in order: the same as {version.splitlines()[0]}")

    for index, pair in enumerate(VERSION_TIES):
        tree = Tree(workspace / f"tie-{index}", main_file(hooks), {name: content(name) for name in pair})
        refused(tree, f"{pair[0]} and {pair[1]}", pair[0], pair[1], "cannot tell apart")


def module_of(task: dict[str, Any]) -> str:
    modules = [key for key in task if "." in key]
    require(len(modules) == 1, f"a task of vfio_boot does not name one module in full: {task!r}")
    return modules[0]


def load(path: Path) -> Any:
    require(path.is_file() and not path.is_symlink(), f"missing or redirected: {path}")
    return yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)


def role_tasks() -> tuple[list[dict[str, Any]], int, list[int]]:
    """The role's tasks, the place of the tool's task, and the places of the writers."""
    tasks = load(ROLE / "tasks/main.yml")
    require(isinstance(tasks, list) and all(isinstance(task, dict) and isinstance(task.get("name"), str)
                                            for task in tasks),
            "vfio_boot tasks are not a flat list of named tasks")
    names = [task["name"] for task in tasks]
    require(len(set(names)) == len(names), "two tasks of vfio_boot have one name")
    require(names.count(TASK_NAME) == 1, f"vfio_boot does not have one task named {TASK_NAME!r}")
    place = names.index(TASK_NAME)
    task = tasks[place]
    # Only this argv may execute from here, so nothing else may ride on it.
    # Its answer is kept: it also names the files whose age the role reads.
    require({"name", "ansible.builtin.command", "changed_when", "register"} <= set(task)
            and set(task) <= {"name", "ansible.builtin.command", "changed_when", "register", "check_mode"},
            f"the hooks task carries other keywords: {sorted(task)!r}")
    require(task["ansible.builtin.command"] == {"argv": TASK_ARGV},
            f"the hooks task does not run the tool on the role's paths: {task['ansible.builtin.command']!r}")
    require(task["changed_when"] is False, "the hooks task only reads but may report a change")
    writers = [index for index, other in enumerate(tasks)
               if module_of(other) not in READ_ONLY
               and not (module_of(other) == "ansible.builtin.command" and other.get("changed_when") is False)]
    return tasks, place, writers


def check_role() -> None:
    tasks, place, writers = role_tasks()
    written = {tasks[index]["name"] for index in writers}
    for name in ("Install the boot profiles", "Early-bind vfio in the initramfs",
                 "Make VFIO the normal laboratory boot path", "Retire the installer's unguarded bootstrap entry",
                 "Record that the vfio_boot brick landed"):
        require(name in written, f"{name!r} is no longer seen as a task that writes: {sorted(written)!r}")
    require(place < min(writers),
            f"the hooks are read after {tasks[min(writers)]['name']!r}, which writes")
    require(tasks[place].get("check_mode") is False,
            "the hooks task does not run in check mode, where the play would go on to what it previews")

    defaults = load(ROLE / "defaults/main.yml")
    expected = {
        "vfio_boot_repository_root": "{{ playbook_dir | dirname }}",
        "vfio_boot_python_bin": "/usr/bin/python",
        "vfio_boot_hooks_tool": "{{ (vfio_boot_repository_root, 'tools/initramfs_hooks.py') | path_join }}",
        "vfio_boot_initramfs_drop_in":
            "{{ (vfio_boot_repository_root, 'roles/vfio_boot/files/10-vfio.conf') | path_join }}",
        "vfio_boot_mkinitcpio_config": "/etc/mkinitcpio.conf",
        "vfio_boot_mkinitcpio_presets": "/etc/mkinitcpio.d",
    }
    for key, value in expected.items():
        require(defaults.get(key) == value, f"vfio_boot default {key} is {defaults.get(key)!r}, not {value!r}")

    # The drop-in given to the tool is the one the role installs, under the
    # name and in the directory mkinitcpio reads it from.
    copies = [task["ansible.builtin.copy"] for task in tasks if "ansible.builtin.copy" in task]
    require(len(copies) == 1 and copies[0].get("src") == DROP_IN_NAME
            and copies[0].get("dest") == f"{expected['vfio_boot_mkinitcpio_config']}.d/{DROP_IN_NAME}",
            f"the role no longer installs {DROP_IN_NAME} beside the main file: {copies!r}")
    require(DROP_IN.is_file() and not DROP_IN.is_symlink(), "missing or redirected drop-in")
    # `mkinitcpio -P` reads every preset and, without -c, the files above.
    # The role runs it itself (tests/vfio_boot_rebuild_contract.py).
    commands = [task["ansible.builtin.command"] for index, task in enumerate(tasks)
                if "ansible.builtin.command" in task and index in writers]
    require(commands == [{"argv": ["{{ vfio_boot_mkinitcpio_bin }}", "-P"]}]
            and defaults.get("vfio_boot_mkinitcpio_bin") == "/usr/bin/mkinitcpio",
            f"the initramfs is no longer rebuilt by `mkinitcpio -P`: {commands!r}")


def run_play(tasks: list[dict[str, Any]], place: int, tree: Tree, check: bool) -> tuple[int, dict[str, Any]]:
    executable = shutil.which("ansible-playbook")
    require(executable is not None, "ansible-playbook is required for the runtime fixture")
    with tempfile.TemporaryDirectory(prefix="hooks-contract-") as temporary:
        workspace = Path(temporary)
        callbacks = workspace / "callbacks"
        callbacks.mkdir()
        (callbacks / "esp_contract.py").write_text(CALLBACK, encoding="utf-8")
        configuration = workspace / "ansible.cfg"
        configuration.write_text(f"[defaults]\nstdout_callback = esp_contract\n"
                                 f"callback_plugins = {callbacks}\nretry_files_enabled = False\n",
                                 encoding="utf-8")
        variables = {"vfio_boot_repository_root": str(ROOT), "vfio_boot_python_bin": sys.executable,
                     "vfio_boot_mkinitcpio_config": str(tree.config),
                     "vfio_boot_mkinitcpio_presets": str(tree.presets),
                     "ansible_python_interpreter": sys.executable}
        overrides = workspace / "overrides.json"
        overrides.write_text(json.dumps(variables), encoding="utf-8")
        guard = {"name": GUARD_NAME, "ansible.builtin.assert": {"that": [
            f"{key} == {json.dumps(value)}" for key, value in variables.items()
        ] + [f"vfio_boot_hooks_tool == {json.dumps(str(TOOL))}",
             f"vfio_boot_initramfs_drop_in == {json.dumps(str(DROP_IN))}"]}}
        # The real task where the role has it; a stand-in for every other
        # task, so that the play shows how far it gets and can write nothing.
        body = [task if index == place else {"name": task["name"], "ansible.builtin.debug": {"msg": "stand-in"}}
                for index, task in enumerate(tasks)]
        play = [{"name": "Run the hooks task in its place in vfio_boot", "hosts": "localhost",
                 "connection": "local", "gather_facts": False, "become": False,
                 "vars_files": [str(ROLE / "defaults/main.yml")], "pre_tasks": [guard], "tasks": body}]
        play_path = workspace / "hooks.yml"
        play_path.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
        argv = [executable, "-i", "localhost,", "--connection", "local",
                "--extra-vars", f"@{overrides}", str(play_path)]
        if check:
            argv.append("--check")
        with subprocess.Popen(argv, cwd=workspace, env=child_environment(workspace, configuration),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, start_new_session=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                stdout, stderr = process.communicate()
                require(False, f"runtime ansible-playbook timed out: {stdout}\n{stderr}")
        try:
            report = json.loads(stdout)
        except json.JSONDecodeError:
            require(False, f"runtime ansible-playbook produced no JSON report: rc={process.returncode}\n"
                    f"{stdout}\n{stderr}")
        require(isinstance(report, dict), f"invalid runtime report: {report!r}")
        return process.returncode, report


def check_runtime(workspace: Path, hooks: str) -> None:
    """Contract 5: a refusal stops the role before every task that writes."""
    tasks, place, writers = role_tasks()
    names = [task["name"] for task in tasks]
    written = [names[index] for index in writers]
    foreign = Tree(workspace / "runtime-foreign", main_file(UDEV_ENCRYPT))
    first_laptop = Tree(workspace / "runtime-first-laptop", main_file(hooks),
                        {DROP_IN_NAME: DROP_IN.read_text(encoding="utf-8")})
    sentence = run_tool(foreign.argv()).stderr.strip()
    for check in (False, True):
        for case, tree, refusal in (("refused", foreign, True), ("accepted", first_laptop, False)):
            context = f"runtime {case} ({'--check' if check else 'normal'})"
            rc, report = run_play(tasks, place, tree, check)
            recorded = report.get("events", [])
            require(recorded and recorded[0].get("task") == GUARD_NAME and recorded[0].get("status") == "ok",
                    f"{context}: the fixture guard failed before the role's task: {recorded!r}")
            events = recorded[1:]
            outcomes = [(event.get("task"), event.get("status")) for event in events]
            require(all(event.get("host") == "localhost" for event in events), f"{context}: execution escaped localhost")
            reached = [name for name, _ in outcomes if name in written]
            decision = next((event for event in events if event.get("task") == TASK_NAME), None)
            require(decision is not None, f"{context}: the hooks task never ran: {outcomes!r}")
            result = decision["result"]
            summary = report.get("stats", {}).get("localhost", {})
            require(summary.get("changed") == 0, f"{context}: a change was reported: {summary!r}")
            if refusal:
                require(not reached, f"{context}: tasks that write were reached: {reached!r}")
                require(outcomes == [*((name, "ok") for name in names[:place]), (TASK_NAME, "failed")],
                        f"{context}: the role did not stop at the hooks task: {outcomes!r}")
                require(rc == 2 and result.get("rc") == 2 and result.get("stdout") == ""
                        and result.get("stderr", "").strip() == sentence and sentence.endswith(UNCHANGED),
                        f"{context}: not the tool's refusal: process rc={rc}, result={result!r}")
                require(summary.get("failures") == 1 and summary.get("ignored") == 0
                        and summary.get("rescued") == 0 and summary.get("skipped") == 0,
                        f"{context}: the failure did not end the play: {summary!r}")
            else:
                require(rc == 0 and outcomes == [(name, "ok") for name in names],
                        f"{context}: the role did not go on after an accepted initramfs: rc={rc} {outcomes!r}")
                require(json.loads(result.get("stdout", "null")).get("hooks") == hooks.split(),
                        f"{context}: the task did not get the tool's answer: {result!r}")
            print(f"{context}: {'stopped at the hooks task, no writer reached' if refusal else 'every task reached'}, "
                  "changed=0")


def main() -> int:
    hooks = installer_hooks()
    require(all(hook in hooks.split() for hook in REQUIRED),
            f"the installer's hooks no longer hold {REQUIRED}: {hooks!r}")
    require(TOOL.is_file() and not TOOL.is_symlink() and not TOOL.parent.is_symlink(),
            "missing or redirected tools/initramfs_hooks.py")
    with tempfile.TemporaryDirectory(prefix="hooks-contract-trees-") as temporary:
        workspace = Path(temporary)
        check_accepted(workspace, hooks)
        check_refused(workspace, hooks)
        check_files_are_data(workspace, hooks)
        check_order(workspace, hooks)
        check_runtime(workspace, hooks)
        check_role()
    print("vfio_boot hooks contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
