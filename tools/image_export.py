#!/usr/bin/env python3
"""Copy one sealed base image out of the image store, replacing nothing.

The request is one JSON mapping on standard input, so that the directory, which
names an account when it is a mounted stick, is not on a command line:

    base             the sealed base in the store, read and never written
    sha256           the digest the manifest pins for it
    manifest         the checked-in manifest, copied as it is
    manifest_sha256  the digest of the manifest that was planned
    directory        where the three files go
    store            the image store, which the directory must be outside of

After preflight, each file is written as <name>.partial and flushed. The tool
asks the kernel to drop the cached pages and reads the file back. Only verified
files get their names, the image last. On failure it tries to remove its own
files and reports any names it had to leave alone.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import re
import signal
import stat
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

CHUNK = 1024 * 1024
# The device is made to keep up, so that a slow one is never asked for the whole image at once.
FLUSH_EVERY = 64 * CHUNK
# The largest file FAT can hold is one byte short of 4 GiB.
FAT_LIMIT = 4 * 1024 * 1024 * 1024 - 1
FAT_TYPES = {"vfat", "msdos"}
MANIFEST_LIMIT = 1024 * 1024
MOUNTINFO = Path("/proc/self/mountinfo")
PARTIAL = ".partial"
RENAME_NOREPLACE = 1
REQUEST_KEYS = {"base", "sha256", "manifest", "manifest_sha256", "directory", "store"}
SHA_RE = re.compile(r"^[a-f0-9]{64}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


class ExportError(Exception):
    """The image stays where it is. The message never names the directory."""


def within(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent.rstrip(os.sep) + os.sep)


def read_request(stream: Any) -> dict[str, str]:
    try:
        request = json.load(stream)
    except (OSError, ValueError) as exc:
        raise ExportError("the request is not one JSON mapping") from exc
    if not isinstance(request, dict) or set(request) != REQUEST_KEYS:
        raise ExportError(f"the request must have exactly these keys: {', '.join(sorted(REQUEST_KEYS))}")
    if not all(isinstance(value, str) and value for value in request.values()):
        raise ExportError("every value of the request must be a non-empty string")
    if not all(SHA_RE.fullmatch(request[key]) for key in ("sha256", "manifest_sha256")):
        raise ExportError("the digests of the request must be lowercase SHA-256")
    return request


def open_regular(path: str, what: str) -> int:
    """One regular file that is not a link, for reading only."""
    if not os.path.isabs(path):
        raise ExportError(f"{what} must be named by an absolute path")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise ExportError(f"{what} cannot be opened for reading: {exc.strerror}") from exc
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ExportError(f"{what} is not a regular file")
    return descriptor


def chunks_of(descriptor: int) -> Iterator[bytes]:
    while True:
        chunk = os.read(descriptor, CHUNK)
        if not chunk:
            return
        yield chunk


def read_manifest(path: str, sha256: str) -> bytes:
    descriptor = open_regular(path, "the manifest")
    try:
        if os.fstat(descriptor).st_size > MANIFEST_LIMIT:
            raise ExportError("the manifest is larger than any image manifest")
        data = b"".join(chunks_of(descriptor))
    finally:
        os.close(descriptor)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ExportError("the manifest changed since the export was planned; nothing was written")
    return data


def open_directory(directory: str, store: str) -> tuple[int, str]:
    """The directory itself, named without a link, outside the image store."""
    if not os.path.isabs(directory):
        raise ExportError("the export directory must be an absolute path")
    try:
        found = os.lstat(directory)
    except FileNotFoundError as exc:
        raise ExportError("the export directory does not exist; it is never created") from exc
    except OSError as exc:
        raise ExportError(f"the export directory cannot be inspected: {exc.strerror}") from exc
    if stat.S_ISLNK(found.st_mode):
        raise ExportError("the export directory is a link; name the directory itself")
    if not stat.S_ISDIR(found.st_mode):
        raise ExportError("the export directory is not a directory")
    real = os.path.realpath(directory)
    if real != os.path.normpath(directory):
        raise ExportError("the export directory is reached through a link; name the directory itself")
    if within(real, os.path.realpath(store)):
        raise ExportError("the export directory is inside the image store; an export leaves the store")
    try:
        descriptor = os.open(real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise ExportError(f"the export directory cannot be opened: {exc.strerror}") from exc
    opened = os.fstat(descriptor)
    if (opened.st_dev, opened.st_ino) != (found.st_dev, found.st_ino):
        os.close(descriptor)
        raise ExportError("the export directory changed while it was inspected")
    return descriptor, real


def filesystem_type(real: str) -> str:
    """The type of the filesystem mounted nearest above a path, as the kernel
    lists it: the last entry among those with the longest mount point."""
    try:
        lines = MOUNTINFO.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError as exc:
        raise ExportError("the mount table cannot be read, so it is not known which filesystem "
                          "the export directory is on") from exc
    best = ("", "")
    for line in lines:
        fields = line.split(" ")
        if "-" not in fields or len(fields) < 7:
            continue
        separator = fields.index("-")
        if separator + 1 >= len(fields):
            continue
        point = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), fields[4])
        if within(real, point) and len(point) >= len(best[0]):
            best = (point, fields[separator + 1])
    if not best[1]:
        raise ExportError("the mount table does not say which filesystem the export directory is on")
    return best[1]


def preflight(directory: int, real: str, files: list[dict[str, Any]]) -> dict[str, Any]:
    """Every refusal that needs no write. Returns what would be written."""
    for entry in files:
        for name in (entry["name"], entry["name"] + PARTIAL):
            try:
                os.lstat(name, dir_fd=directory)
            except FileNotFoundError:
                continue
            raise ExportError(f"{name} is already in the export directory; nothing is ever replaced. "
                              "Choose another directory, or remove it yourself if it is yours")
    fstype = filesystem_type(real)
    largest = max(entry["bytes"] for entry in files)
    if fstype in FAT_TYPES and largest > FAT_LIMIT:
        raise ExportError(f"the export directory is on a FAT filesystem ({fstype}), which cannot hold a file "
                          f"of {largest} bytes: its limit is {FAT_LIMIT}. Use a device formatted as "
                          "exFAT, ext4 or Btrfs")
    room = os.fstatvfs(directory)
    block = room.f_frsize or 1
    required = sum(-(-entry["bytes"] // block) * block for entry in files)
    available = room.f_bavail * room.f_frsize
    if required > available:
        raise ExportError(f"the export needs {required} bytes and the export directory has {available} "
                          "bytes free")
    return {"filesystem": fstype, "required_bytes": required, "available_bytes": available, "files": files}


def drop_from_cache(descriptor: int) -> None:
    """Ask the kernel to forget its copy, so that the read back comes from the device."""
    os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)


def write_and_flush(descriptor: int, entry: dict[str, Any], chunks: Iterable[bytes],
                    go_on: Callable[[], None]) -> None:
    name = entry["name"]
    digest = hashlib.sha256()
    written = 0
    for chunk in chunks:
        go_on()
        digest.update(chunk)
        view = memoryview(chunk)
        while view:
            view = view[os.write(descriptor, view):]
        written += len(chunk)
        if written % FLUSH_EVERY < len(chunk):
            os.fsync(descriptor)
    if written != entry["bytes"] or digest.hexdigest() != entry["sha256"]:
        raise ExportError(f"{name} as it was read is not what was planned: the base is not the sealed "
                          "image the manifest names, or changed while it was copied")
    os.fsync(descriptor)
    drop_from_cache(descriptor)


def write_verified(directory: int, entry: dict[str, Any], chunks: Iterable[bytes], created: dict[str, int],
                   go_on: Callable[[], None]) -> None:
    """Keep the original file open until its name is final or cleanup ends.
    Even after an unlink its inode cannot be reused for a different file."""
    name = entry["name"]
    partial = name + PARTIAL
    writer = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=directory)
    created[partial] = writer
    write_and_flush(writer, entry, chunks, go_on)
    go_on()
    reader = os.open(partial, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
    try:
        if not os.path.samestat(os.fstat(writer), os.fstat(reader)):
            raise ExportError(f"{partial} changed before it could be read back")
    except BaseException:
        os.close(reader)
        raise
    created[partial] = reader
    os.close(writer)
    digest = hashlib.sha256()
    for chunk in chunks_of(reader):
        go_on()
        digest.update(chunk)
    if digest.hexdigest() != entry["sha256"]:
        raise ExportError(f"{name} read back from the export directory is not what was written to it: "
                          "the device or its filesystem does not keep data")


def rename_without_replacing(directory: int, old: str, new: str) -> bool:
    """Rename inside one directory unless the new name exists, as one step of
    the kernel. False when the kernel or the filesystem has no such step."""
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except (AttributeError, OSError):
        return False
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(directory, os.fsencode(old), directory, os.fsencode(new), RENAME_NOREPLACE) == 0:
        return True
    error = ctypes.get_errno()
    if error in (errno.EINVAL, errno.ENOSYS):
        return False
    raise OSError(error, os.strerror(error), new)


def still_ours(directory: int, name: str, descriptor: int) -> bool:
    return os.path.samestat(os.fstat(descriptor), os.lstat(name, dir_fd=directory))


def place(directory: int, name: str, created: dict[str, int]) -> None:
    """Give a verified partial file its name without replacing a late arrival."""
    partial = name + PARTIAL
    if not still_ours(directory, partial, created[partial]):
        raise ExportError(f"{partial} changed after verification")
    try:
        if not rename_without_replacing(directory, partial, name):
            # A plain rename can overwrite a file created after a last look.
            # A hard link claims the name exclusively or fails. Both names
            # belong to this run until the unlink succeeds.
            os.link(partial, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            created[name] = created[partial]
            if not still_ours(directory, partial, created[partial]):
                raise ExportError(f"{partial} changed while assigning its final name")
            os.unlink(partial, dir_fd=directory)
    except FileExistsError as exc:
        raise ExportError(f"{name} appeared in the export directory during the copy; it was not replaced") from exc
    created[name] = created.pop(partial)


def sync_directory(directory: int) -> None:
    try:
        os.fsync(directory)
    except OSError as exc:
        # A filesystem that cannot flush a directory says so; the files are flushed already.
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise


@contextmanager
def interruptions_as_failures() -> Iterator[Callable[[], None]]:
    """A signal that would end the process is only remembered. What is yielded
    raises once one came, and is called where a failure is cleaned up after:
    no signal ends the process between a file's creation and its removal."""
    came: list[int] = []

    def remember(number: int, frame: Any) -> None:
        came.append(number)

    def go_on() -> None:
        if came:
            raise ExportError(f"interrupted by signal {came[0]}")

    previous = {number: signal.signal(number, remember) for number in SIGNALS}
    try:
        yield go_on
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def write_all(directory: int, sources: list[tuple[dict[str, Any], Iterable[bytes]]]) -> None:
    created: dict[str, int] = {}
    with interruptions_as_failures() as go_on:
        try:
            for entry, chunks in sources:
                write_verified(directory, entry, chunks, created, go_on)
            go_on()
            # The image gets its name last: where it has one, the export is whole.
            for entry, _ in reversed(sources):
                place(directory, entry["name"], created)
            for name, descriptor in created.items():
                if not still_ours(directory, name, descriptor):
                    raise ExportError(f"{name} changed while the export was being completed")
            sync_directory(directory)
        except BaseException as exc:
            if isinstance(exc, ExportError):
                reason = str(exc)
            elif isinstance(exc, OSError):
                reason = f"writing to the export directory failed ({exc.strerror})"
            else:
                reason = ""
            outcome = remove_created(directory, created)
            close_error = close_created(created)
            if not reason:
                raise
            raise ExportError(f"{reason}; {outcome}{close_error}") from exc
        close_error = close_created(created)
        if close_error:
            raise ExportError(f"the three files were placed and remain in the directory{close_error}")


def close_created(created: dict[str, int]) -> str:
    """Two names can refer to one descriptor during a failed hard link fallback."""
    failures = []
    for descriptor in set(created.values()):
        try:
            os.close(descriptor)
        except OSError as error:
            failures.append(error.strerror)
    return f"; closing exported files failed ({', '.join(failures)})" if failures else ""


def remove_created(directory: int, created: dict[str, int]) -> str:
    """Remove every file this run created, going on past one that cannot be
    removed, and say what became of them. A device that stopped taking changes
    keeps what it has: the caller's reason must not be lost to that."""
    left = []
    changed = []
    for name, descriptor in created.items():
        try:
            if not still_ours(directory, name, descriptor):
                changed.append(name)
                continue
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass
        except OSError as failure:
            left.append(f"{name} ({failure.strerror})")
    try:
        sync_directory(directory)
    except OSError as failure:
        unflushed = f", but the removal may not have reached the device ({failure.strerror})"
    else:
        unflushed = ""
    if left or changed:
        details = []
        if left:
            details.append(f"this run could not remove {', '.join(left)}")
        if changed:
            details.append(f"these names changed and were left alone: {', '.join(changed)}")
        return "; ".join(details) + unflushed
    return f"what this run wrote was removed{unflushed}"


def export(request: dict[str, str], plan_only: bool) -> dict[str, Any]:
    store = os.path.realpath(request["store"])
    base = open_regular(request["base"], "the sealed base")
    try:
        if not within(os.path.realpath(request["base"]), store):
            raise ExportError("the sealed base is not in the image store")
        manifest = read_manifest(request["manifest"], request["manifest_sha256"])
        image_name = os.path.basename(request["base"])
        manifest_name = os.path.basename(request["manifest"])
        checksum = f"{request['sha256']}  {image_name}\n".encode()
        files = [
            {"name": image_name, "bytes": os.fstat(base).st_size, "sha256": request["sha256"]},
            {"name": manifest_name, "bytes": len(manifest), "sha256": request["manifest_sha256"]},
            {"name": image_name + ".sha256", "bytes": len(checksum), "sha256": hashlib.sha256(checksum).hexdigest()},
        ]
        names = [entry["name"] for entry in files]
        if len(set(names)) != len(names) or not all(
                NAME_RE.fullmatch(name) and not name.endswith(PARTIAL) for name in names):
            raise ExportError("the image and its manifest must have two different, plain file names")
        directory, real = open_directory(request["directory"], store)
        try:
            answer = preflight(directory, real, files)
            if not plan_only:
                write_all(directory, [(files[0], chunks_of(base)), (files[1], [manifest]), (files[2], [checksum])])
            return {**answer, "written": not plan_only}
        finally:
            os.close(directory)
    finally:
        os.close(base)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan-only", action="store_true",
                        help="refuse what would be refused and say what would be written; write nothing")
    args = parser.parse_args()
    try:
        answer = export(read_request(sys.stdin), args.plan_only)
    except ExportError as exc:
        print(f"image export refused: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"image export refused: {exc.strerror or type(exc).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(answer, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
