# SPDX-License-Identifier: GPL-3.0-or-later
"""Extend the reviewed live root (a SquashFS pseudo file) with the signed GTK
packages, the bootstrap, the graphical installer, the platform bundle and the
device firmware the live system needs to reach a network."""
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.dont_write_bytecode = True
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[1] / 'tools'))
from installation_plan import policy_bytes  # noqa: E402

spec = importlib.util.spec_from_file_location('platform_files', here / 'platform-files.py')
platform_files = importlib.util.module_from_spec(spec)
spec.loader.exec_module(platform_files)

base, new, lab, repo, firmware = map(Path, sys.argv[1:])
# Wi-Fi (Intel, Realtek, MediaTek, Qualcomm Atheros, Broadcom) and AMD
# graphics, which shows nothing without its firmware; WHENCE carries the terms.
FIRMWARE = ('intel', 'realtek', 'mediatek', 'atheros', 'broadcom', 'amdgpu', 'whence')
inputs = {
    'etc/custosphera-graphical-preview.sh': new / 'live-install.sh',
    'etc/systemd/system/custosphera-graphical-preview.service': new / 'live-install.service',
}
share = 'usr/share/custosphera-live-preview'
packages = sorted((lab / 'packages').glob('*.pkg.tar.zst'))
if len(packages) != 132:
    raise ValueError(f'Expected the 132 reviewed packages, found {len(packages)}')
for package in packages:
    signature = package.with_name(package.name + '.sig')
    if not signature.is_file() or signature.is_symlink() or signature.stat().st_size == 0:
        raise ValueError(f'Missing detached signature for {package.name}')
    for file in (package, signature):
        inputs[f'{share}/packages/{file.name}'] = file
for name in ('installer', 'bootstrap', 'tools/installation_plan.py', 'tools/installation_run.py',
             'tools/installation_ui.py', 'tools/installation_ui.css', 'tools/installation_wizard.py',
             'tools/installation_wizard.css', 'tools/first_boot.py', 'tools/assets/custosphera.svg'):
    inputs[f'{share}/{name}'] = repo / 'bootstrap' / name
# How the installer recognises a supported computer (platform-files.py).
# Without it every computer would be refused, so the image is not built.
for name in ('platform/host_profiles.py', 'platform/hardware.json'):
    if not (new / name).is_file():
        raise ValueError(f'Missing {name}: run platform-files.py first')
# The bundle is read once, and the image carries those bytes. The policy is
# derived again from the revision they hold, and each staged file, opened
# without links and with one name, must be the same bytes; the image carries
# the derived ones. Nothing changed since the export reaches the stick.
bundle = policy_bytes(new / 'custosphera.bundle')
with tempfile.TemporaryDirectory() as private:
    copy = Path(private) / 'custosphera.bundle'
    copy.write_bytes(bundle)
    policy = platform_files.bundled_policy(repo, copy)
for name, contents in policy.items():
    if policy_bytes(new / 'platform' / name) != contents:
        raise ValueError(f'platform/{name} differs from the bundled policy')
    inputs[f'{share}/platform/{name}'] = contents
inputs[f'{share}/custosphera.bundle'] = bundle

# Firmware: each package is checked against pacman's keyring, then only its
# firmware and licence files are unpacked into a staging tree.
tree = new / 'firmware-root'
shutil.rmtree(tree, ignore_errors=True)
tree.mkdir()
for name in FIRMWARE:
    found = [file for file in firmware.iterdir()
             if re.fullmatch(rf'linux-firmware-{name}-[0-9][^-]*-[0-9]+-any\.pkg\.tar\.zst', file.name)]
    if len(found) != 1:
        raise ValueError(f'Expected one linux-firmware-{name} package in {firmware}, found {len(found)}')
    package = found[0]
    signature = package.with_name(package.name + '.sig')
    subprocess.run(['pacman-key', '--verify', str(signature), str(package)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with tarfile.open(package, 'r:zst') as archive:
        members = [member for member in archive.getmembers()
                   if member.name.startswith(('usr/lib/firmware/', 'usr/share/licenses/'))]
        archive.extractall(tree, members=members, filter='data')
links = {}
for path in sorted(tree.rglob('*')):
    name = str(path.relative_to(tree))
    if path.is_symlink():
        links[name] = str(path.readlink())
    elif path.is_file():
        inputs[name] = path
for text in [*inputs, *links, *links.values()]:
    if re.search(r'["\\\n]', text):
        raise ValueError(f'Path a pseudo file cannot carry: {text!r}')


def quoted(name):
    """Some Broadcom board files have spaces in their names: mksquashfs takes
    a quoted name; a link target runs to the end of the line as it is."""
    return f'"{name}"' if re.search(r'\s', name) else name


with base.open('rb') as src, (new / 'embedded.pseudo').open('wb') as out:
    existing = set()
    while True:
        line = src.readline()
        if line == b'# START OF DATA - DO NOT MODIFY\n':
            assert src.readline() == b'#\n'
            break
        if not line:
            raise ValueError('Missing SquashFS pseudo-file separator')
        existing.add(line.partition(b' ')[0].decode('utf-8', 'surrogateescape'))
        out.write(line)
    offset = base.stat().st_size - src.tell()
    directories = {str(parent) for name in [*inputs, *links] for parent in Path(name).parents
                   if str(parent) != '.' and str(parent) not in existing}
    for directory in sorted(directories):
        assert directory.startswith((share, 'usr/lib/firmware', 'usr/share/licenses/')), directory
        out.write(f'{quoted(directory)} D 1796616000 755 0 0\n'.encode())
    for name, target in links.items():
        assert name not in existing, name
        out.write(f'{quoted(name)} S 1796616000 777 0 0 {target}\n'.encode())
    for name, file in inputs.items():
        assert name not in existing, name
        if isinstance(file, bytes):
            size = len(file)
        else:
            assert file.is_file() and not file.is_symlink(), file
            size = file.stat().st_size
        out.write(f'{quoted(name)} R 1796616000 644 0 0 {size} {offset} 0\n'.encode())
        offset += size
    out.write(b'etc/systemd/system/multi-user.target.wants/custosphera-graphical-preview.service S 1796616000 777 0 0 ../custosphera-graphical-preview.service\n')
    out.write(b'# START OF DATA - DO NOT MODIFY\n#\n')
    shutil.copyfileobj(src, out)
    for file in inputs.values():
        if isinstance(file, bytes):
            out.write(file)
            continue
        with file.open('rb') as content:
            shutil.copyfileobj(content, out)
print(f'{len(inputs)} files and {len(links)} links embedded')
