#!/usr/bin/env python3
"""Build and read the UEFI variable store with Microsoft's Secure Boot keys.

Arch's edk2-ovmf ships its Secure Boot firmware with an empty variable store,
so no Machine starts with Secure Boot on. roles/kvm_host builds one store that
has the keys a new PC trusts, and installs it only when it has the digest its
defaults record. This tool is how that digest is reviewed:

    python tools/build_microsoft_vars.py --output /tmp/OVMF_VARS.microsoft.4m.fd
    python tools/build_microsoft_vars.py --list /usr/local/share/custosphera/firmware/OVMF_VARS.microsoft.4m.fd

Building needs `virt-fw-vars` (Arch: extra/virt-firmware) and edk2-ovmf, no
root and no guest. The same inputs always give the same bytes: every
certificate, the platform key included, is a published one, so no key is
generated and there is no private key to keep. The result is written only
when it holds exactly CERTIFICATES and has the recorded digest.

Reading a store uses the standard library alone, so the review does not rest
on the tool that wrote it.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import NamedTuple

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "roles/kvm_host/defaults/main.yml"

GLOBAL = uuid.UUID("8be4df61-93ca-11d2-aa0d-00e098032b8c")
IMAGE_SECURITY = uuid.UUID("d719b2cb-3d3a-4596-a3bc-dad00e67656f")
SECURE_BOOT_ENABLE = uuid.UUID("f0a30bc7-af08-4556-99c4-001009c93a44")
CUSTOM_MODE = uuid.UUID("c076ec0c-7028-4399-a072-71ee5c448b9f")
MICROSOFT = uuid.UUID("77fa9abd-0359-4d32-bd60-28f4e78f784b")
X509 = uuid.UUID("a5c059a1-94e4-4aa7-87b5-ab155c2bf072")

NV_DATA = uuid.UUID("fff12b8d-7696-4c8b-a985-2747075b4f50")
AUTHENTICATED = uuid.UUID("aaf32c78-947b-439a-a180-2e144ec37792")

# Non-volatile and boot-time; a key database is also readable at run time and
# takes only updates signed by the key above it.
BOOT_TIME = 0x03
KEY_DATABASE = 0x27

# Every variable the store may hold: its vendor and its attributes.
VARIABLES = {
    "PK": (GLOBAL, KEY_DATABASE),
    "KEK": (GLOBAL, KEY_DATABASE),
    "db": (IMAGE_SECURITY, KEY_DATABASE),
    "dbx": (IMAGE_SECURITY, KEY_DATABASE),
    "SecureBootEnable": (SECURE_BOOT_ENABLE, BOOT_TIME),
    "CustomMode": (CUSTOM_MODE, BOOT_TIME),
}

# Every certificate the store holds: database, common name, SHA-256 of the DER
# file. On 2026-12-26 each one was byte for byte the file Microsoft publishes
# under PreSignedObjects/ in github.com/microsoft/secureboot_objects at
# 81b51ff1a4bcbba9f61464df6c2d9413b86f687d.
CERTIFICATES = (
    ("PK", "Windows OEM Devices PK",
     "2f569e8edaf9657dc4951c29598725255c7f821472db71374211fe44d082546f"),
    ("KEK", "Microsoft Corporation KEK CA 2011",
     "a1117f516a32cefcba3f2d1ace10a87972fd6bbe8fe0d0b996e09e65d802a503"),
    ("KEK", "Microsoft Corporation KEK 2K CA 2023",
     "3cd3f0309edae228767a976dd40d9f4affc4fbd5218f2e8cc3c9dd97e8ac6f9d"),
    ("db", "Microsoft Windows Production PCA 2011",
     "e8e95f0733a55e8bad7be0a1413ee23c51fcea64b3c8fa6a786935fddcc71961"),
    ("db", "Windows UEFI CA 2023",
     "076f1fea90ac29155ebf77c17682f75f1fdd1be196da302dc8461e350a9ae330"),
    ("db", "Microsoft Corporation UEFI CA 2011",
     "48e99b991f57fc52f76149599bff0a58c47154229b9f8d603ac40d3500248507"),
    ("db", "Microsoft UEFI CA 2023",
     "f6124e34125bee3fe6d79a574eaa7b91c0e7bd9d929c1a321178efd611dad901"),
    ("db", "Microsoft Option ROM UEFI CA 2023",
     "e5be3e64c6e66a281457ecdece0d6d0787577aad2a3a0144262c10c14ba8d8f1"),
)


class StoreError(ValueError):
    """The file is not a variable store this tool can vouch for."""


class Variable(NamedTuple):
    vendor: uuid.UUID
    attributes: int
    data: bytes


class Signature(NamedTuple):
    kind: uuid.UUID
    owner: uuid.UUID
    data: bytes


def require(condition: bool, message: str) -> None:
    if not condition:
        raise StoreError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_variables(store: bytes) -> dict[str, Variable]:
    """Every variable of a raw edk2 store; anything unexpected is refused."""
    try:
        require(uuid.UUID(bytes_le=store[16:32]) == NV_DATA and store[40:44] == b"_FVH",
                "this is not a UEFI variable store")
        start = struct.unpack_from("<H", store, 48)[0]
        require(uuid.UUID(bytes_le=store[start:start + 16]) == AUTHENTICATED,
                "the store does not keep authenticated variables")
        size, layout, state = struct.unpack_from("<LBB", store, start + 16)
        require((layout, state) == (0x5A, 0xFE) and start + size <= len(store),
                "the store is not formatted and healthy")
        position, end = start + 28, start + size
        found: dict[str, Variable] = {}
        while store[position:position + 2] == b"\xaa\x55":
            state, attributes = struct.unpack_from("<BxL", store, position + 2)
            name_size, data_size = struct.unpack_from("<LL", store, position + 36)
            body = position + 60
            after = body + name_size + data_size
            require(state == 0x3F, "the store holds a deleted or unfinished variable")
            require(after <= end, "a variable runs past the end of the store")
            name = store[body:body + name_size].decode("utf-16-le").rstrip("\0")
            require(name not in found, f"the store holds {name} twice")
            found[name] = Variable(uuid.UUID(bytes_le=store[position + 44:body]), attributes,
                                   store[body + name_size:after])
            position = (after + 3) & ~3
        require(set(store[position:end]) <= {0xFF}, "the store holds data after its last variable")
    except (struct.error, ValueError) as error:
        raise error if isinstance(error, StoreError) else StoreError(f"the store is damaged: {error}") from error
    return found


def read_signatures(database: bytes) -> list[Signature]:
    """The entries of PK, KEK, db or dbx, in order."""
    found = []
    position = 0
    while position < len(database):
        require(len(database) - position >= 28, "a key database ends in the middle of a list")
        kind = uuid.UUID(bytes_le=database[position:position + 16])
        size, header, entry = struct.unpack_from("<LLL", database, position + 16)
        entries = size - 28 - header
        require(entry > 16 and entries > 0 and entries % entry == 0 and position + size <= len(database),
                "a key database holds a damaged list")
        for offset in range(position + 28 + header, position + size, entry):
            found.append(Signature(kind, uuid.UUID(bytes_le=database[offset:offset + 16]),
                                   database[offset + 16:offset + entry]))
        position += size
    return found


def problems(store: bytes) -> list[str]:
    """Why a Machine started from this store would not have the reviewed Secure Boot."""
    try:
        variables = read_variables(store)
        databases = {name: read_signatures(variables[name].data) for name in ("PK", "KEK", "db")
                     if name in variables}
    except StoreError as error:
        return [str(error)]
    found = []
    for name in sorted(set(variables) - set(VARIABLES)):
        found.append(f"the store holds {name}, which was not reviewed")
    for name, expected in VARIABLES.items():
        if name in variables and variables[name][:2] != expected:
            found.append(f"{name} has another vendor or other attributes than the firmware reads")
    if "PK" not in variables:
        found.append("there is no platform key: the firmware stays in setup mode")
    if "SecureBootEnable" not in variables or variables["SecureBootEnable"].data != b"\x01":
        found.append("Secure Boot is not on")
    if "CustomMode" in variables and variables["CustomMode"].data != b"\x00":
        found.append("the keys can be changed without a signature")
    for name in ("PK", "KEK", "db"):
        reviewed = {sha256: title for database, title, sha256 in CERTIFICATES if database == name}
        held = databases.get(name, [])
        for sha256, title in reviewed.items():
            if (X509, MICROSOFT, sha256) not in [(s.kind, s.owner, digest(s.data)) for s in held]:
                found.append(f"{name} does not hold {title!r}")
        for signature in held:
            if digest(signature.data) not in reviewed:
                found.append(f"{name} holds an entry that was not reviewed: {digest(signature.data)}")
        if len(held) > len(reviewed):
            found.append(f"{name} holds {len(held)} entries, not {len(reviewed)}")
    return found


def describe(store: bytes) -> list[str]:
    titles = {sha256: title for _, title, sha256 in CERTIFICATES}
    lines = [f"sha256 {digest(store)}"]
    for name, variable in sorted(read_variables(store).items()):
        if name in ("PK", "KEK", "db", "dbx"):
            for signature in read_signatures(variable.data):
                sha256 = digest(signature.data)
                title = titles.get(sha256, "not a reviewed certificate")
                if signature.kind == X509:
                    lines.append(f"{name}: certificate {sha256} {title}")
                else:
                    lines.append(f"{name}: hash {signature.data.hex()}")
        else:
            lines.append(f"{name}: {variable.data.hex()}")
    return lines


def build(template: Path, command: str, options: list[str]) -> bytes:
    """The store virt-fw-vars makes from an empty one."""
    with tempfile.TemporaryDirectory(prefix="microsoft-vars-") as directory:
        result = Path(directory) / "store.fd"
        run = subprocess.run([command, "--input", str(template), *options, "--output", str(result)],
                             capture_output=True, text=True, check=False)
        require(run.returncode == 0 and result.is_file(),
                f"virt-fw-vars did not build the store: {run.stderr.strip()[-400:]}")
        return result.read_bytes()


def main() -> int:
    defaults = yaml.safe_load(DEFAULTS.read_text())
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, metavar="STORE", help="build the store and write it here")
    action.add_argument("--list", type=Path, metavar="STORE", help="print and check what a store holds")
    parser.add_argument("--template", type=Path, metavar="EMPTY",
                        default=Path(defaults["kvm_host_ovmf_empty_store"]),
                        help="the empty store of edk2-ovmf (default: %(default)s)")
    options = parser.parse_args()
    try:
        if options.list:
            store = options.list.read_bytes()
            print("\n".join(describe(store)))
        else:
            require(digest(options.template.read_bytes()) == defaults["kvm_host_ovmf_empty_store_sha256"],
                    f"{options.template} is not the reviewed empty store")
            command = shutil.which("virt-fw-vars")
            require(command is not None, "virt-fw-vars is not installed (Arch: extra/virt-firmware)")
            store = build(options.template, str(command), defaults["kvm_host_ovmf_enrol_options"])
        found = problems(store)
        require(not found, "; ".join(found))
        require(digest(store) == defaults["kvm_host_ovmf_microsoft_store_sha256"],
                f"the store is {digest(store)}, not the one roles/kvm_host/defaults/main.yml records")
        if options.output:
            options.output.write_bytes(store)
            print(f"built {options.output}: sha256 {digest(store)}")
    except (OSError, StoreError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
