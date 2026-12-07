# SPDX-License-Identifier: GPL-3.0-or-later
"""Extend the reviewed live root (a SquashFS pseudo file) with the signed GTK
packages, the bootstrap, the graphical installer and the platform bundle."""
from pathlib import Path
import shutil
import sys

base, new, lab, repo = map(Path, sys.argv[1:])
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
             'tools/installation_wizard.css', 'tools/assets/custosphera.svg'):
    inputs[f'{share}/{name}'] = repo / 'bootstrap' / name
inputs[f'{share}/custosphera.bundle'] = new / 'custosphera.bundle'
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
    directories = {str(parent) for name in inputs for parent in Path(name).parents
                   if str(parent).startswith(share)}
    for directory in sorted(directories):
        assert directory not in existing
        out.write(f'{directory} D 1796616000 755 0 0\n'.encode())
    for name, file in inputs.items():
        assert name not in existing and file.is_file() and not file.is_symlink(), file
        size = file.stat().st_size
        out.write(f'{name} R 1796616000 644 0 0 {size} {offset} 0\n'.encode())
        offset += size
    out.write(b'etc/systemd/system/multi-user.target.wants/custosphera-graphical-preview.service S 1796616000 777 0 0 ../custosphera-graphical-preview.service\n')
    out.write(b'# START OF DATA - DO NOT MODIFY\n#\n')
    shutil.copyfileobj(src, out)
    for file in inputs.values():
        with file.open('rb') as content:
            shutil.copyfileobj(content, out)
print(f'{len(inputs)} files embedded')
