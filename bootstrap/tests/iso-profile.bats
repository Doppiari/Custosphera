#!/usr/bin/env bats
# Parsed profile contracts. Each rejection is paired with a restored control.

setup() {
	REPO=$(cd "$BATS_TEST_DIRNAME/.." && pwd)
	FIXTURE="$BATS_TEST_TMPDIR/source"
	mkdir -p "$FIXTURE"
	cp -a "$REPO/iso" "$FIXTURE/iso"
}

@test "the development profile passes the real static validator" {
	run python3 "$REPO/iso/build" --check-profile --root "$FIXTURE"
	[ "$status" -eq 0 ]
}

@test "source archives carry the approved planner artwork and only the headless ISO archive leaves it out" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile

repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
artwork = api['PLANNER_ARTWORK']
asset = root / artwork
attributes = root / '.gitattributes'
original = (repo / artwork).read_bytes()
mark = (repo / '.gitattributes').read_text()
count = 0


def git(*arguments):
    return subprocess.run(['git', '-C', str(root), '-c', 'user.name=ISO fixture',
                           '-c', 'user.email=fixture@invalid.example', '-c', 'commit.gpgsign=false',
                           *arguments], check=True, capture_output=True).stdout


def commit(message):
    git('add', '-A')
    git('commit', '-qm', message)
    return git('rev-parse', '--verify', 'HEAD^{commit}').decode().strip()


def scratch():
    global count
    count += 1
    return root.parent / f'archive-{count}'


def refused(label, revision):
    try:
        api['archive_tree'](root, revision, scratch())
    except api['Refusal'] as error:
        assert 'contains artwork' in str(error), f'{label}: {error}'
    else:
        raise AssertionError(f'the ISO archive accepted {label}')


def left_out(label, revision):
    exported = scratch()
    api['archive_tree'](root, revision, exported)
    assert not os.path.lexists(exported / artwork), f'{label}: the ISO archive carries the avatar'
    assert (exported / '.gitattributes').read_text() == mark, label
    assert (exported / 'iso/build').read_bytes() == (repo / 'iso/build').read_bytes(), label
    return exported


def profile_calls_it_artwork():
    return any(f'{artwork} is artwork' in error for error in api['check_profile'](root))


asset.parent.mkdir(parents=True)
asset.write_bytes(original)
git('init', '-q')
git('add', '.')
assert profile_calls_it_artwork()
unmarked = commit('An avatar without the mark')
refused('an avatar without the mark', unmarked)

# A mark that came after the commit is not in it: neither in the working
# tree nor staged.
attributes.write_text(mark)
assert profile_calls_it_artwork(), 'a mark outside the index passed the profile'
refused('a mark that is only in the working tree', unmarked)
git('add', '.gitattributes')
refused('a mark that is only staged', unmarked)
marked = commit('The marked avatar')

# The regression: an ordinary source archive carries the avatar.
with tarfile.open(fileobj=io.BytesIO(git('archive', '--format=tar', 'HEAD'))) as source:
    names = source.getnames()
    assert artwork in names, f'a source archive lacks the avatar: {names}'
    member = source.getmember(artwork)
    assert member.isfile(), member
    assert source.extractfile(member).read() == original
assert api['check_profile'](root) == []

# The headless ISO archive of the same commit leaves out that one file.
assert api['check_profile'](left_out('the marked commit', marked)) == []

# What the commit says holds when the mark is later taken away.
attributes.unlink()
left_out('a mark removed from the working tree', marked)
git('add', '-A')
assert profile_calls_it_artwork(), 'the profile kept a mark that left the index'
left_out('a mark removed from the index', marked)
git('reset', '-q', '--hard', marked)

# A mark that carries a value is not the mark.
attributes.write_text(mark.rstrip('\n') + '=headless\n')
refused('a mark with a value', commit('A mark with a value'))
git('reset', '-q', '--hard', marked)

# No other artwork goes the same way, marked or not.
for label, line in [('a second artwork', ''), ('a second marked artwork', '/tools/assets/second.svg iso-export-ignore\n')]:
    asset.with_name('second.svg').write_bytes(original)
    attributes.write_text(mark + line)
    refused(label, commit(label))
    git('reset', '-q', '--hard', marked)

# Only a regular file is left out: not a link and not a directory.
predicate = api['archive_tree'].__globals__


def link():
    asset.unlink()
    asset.symlink_to('../../iso/build')


def directory():
    asset.unlink()
    asset.mkdir()
    (asset / 'inner').write_text('fixture\n')


for label, replace in [('a link in the place of the avatar', link),
                       ('a directory in the place of the avatar', directory)]:
    replace()
    git('add', '-A')
    assert not api['planner_artwork_is_excluded'](root), f'{label}: accepted in the index'
    # What is staged says nothing about an earlier commit.
    assert api['planner_artwork_is_excluded'](root, marked), f'{label}: the index answered for a commit'
    if replace is link:
        assert profile_calls_it_artwork(), 'a marked link passed the profile'
    revision = commit(label)
    assert not api['planner_artwork_is_excluded'](root, revision), f'{label}: accepted in the commit'
    refused(label, revision)
    # The archive member is judged by itself too.
    genuine = predicate['planner_artwork_is_excluded']
    predicate['planner_artwork_is_excluded'] = lambda *_arguments: True
    try:
        refused(label + ', with the mark taken for granted', revision)
    finally:
        predicate['planner_artwork_is_excluded'] = genuine
    git('reset', '-q', '--hard', marked)

# An avatar the index holds in conflict is not one regular file.
blob = git('rev-parse', '--verify', f'{marked}:{artwork}').decode().strip()
conflict = f'0 {"0" * len(blob)}\t{artwork}\n' + ''.join(
    f'100644 {blob} {stage}\t{artwork}\n' for stage in (2, 3))
subprocess.run(['git', '-C', str(root), 'update-index', '--index-info'], input=conflict.encode(), check=True)
staged = git('ls-files', '--stage', '--', artwork).decode().splitlines()
assert [entry.split()[2] for entry in staged] == ['2', '3'], staged
assert not api['planner_artwork_is_excluded'](root), 'an avatar in conflict was accepted'
assert profile_calls_it_artwork(), 'an avatar in conflict passed the profile'
git('reset', '-q', '--hard', marked)

assert api['planner_artwork_is_excluded'](root) and api['planner_artwork_is_excluded'](root, marked)
left_out('the marked commit, after every refusal', marked)
PY
}

@test "live accounts boot paths loader keys and permissions are exact" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
from pathlib import Path
import runpy
import sys

repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
profile = root / 'iso/profile'
assert api['check_profile'](root) == []
survived = []
cases = [
    ('P35-root-shell', 'airootfs/etc/passwd', '/usr/bin/bash', '/root/arch-bootstrap/bootstrap'),
    ('P35-extra-root', 'airootfs/etc/passwd', '\n', '\nalternate:x:0:0:root:/root:/usr/bin/bash\n'),
    ('P36-hostname', 'airootfs/etc/hostname', 'hyperlab-installer', 'unexpected'),
    ('P37-loader-extra', 'efiboot/loader/loader.conf', 'timeout 5', 'timeout 5\nauto-entries yes'),
    ('P37-loader-duplicate', 'efiboot/loader/loader.conf', 'timeout 5', 'timeout 5\ntimeout 0'),
    ('P37-loader-missing', 'efiboot/loader/loader.conf', 'timeout 5\n', ''),
    ('P37-loader-timeout', 'efiboot/loader/loader.conf', 'timeout 5', 'timeout 0'),
    ('P38-linux', 'efiboot/loader/entries/01-live.conf', '/%INSTALL_DIR%/boot/%ARCH%/vmlinuz-linux', '/other-kernel'),
    ('P38-initrd', 'efiboot/loader/entries/01-live.conf', '/%INSTALL_DIR%/boot/%ARCH%/initramfs-linux.img', '/other-initramfs'),
    ('P38-sort-key', 'efiboot/loader/entries/01-live.conf', 'sort-key 01', 'sort-key 99'),
    ('P39-shadow-mode', 'profiledef.sh', '0:0:400', '0:0:644'),
    ('P39-root-mode', 'profiledef.sh', '0:0:750', '0:0:777'),
    ('P39-missing-mode', 'profiledef.sh', '  ["/etc/shadow"]="0:0:400"\n', ''),
    ('P39-extra-mode', 'profiledef.sh', 'file_permissions=(', 'file_permissions=(\n  ["/etc/passwd"]="0:0:644"'),
]
for name, relative, old, new in cases:
    path = profile / relative
    original = path.read_text()
    assert old in original, name
    path.write_text(original.replace(old, new, 1))
    try:
        errors = api['check_profile'](root)
        if not errors:
            survived.append(name)
        print(f'{name}: {errors or "mutation stayed green"}')
    finally:
        path.write_text(original)
    assert api['check_profile'](root) == [], f'{name}: restoration failed'
    print(name + ': restored green')
assert not survived, survived
PY
}

@test "every static profile invariant rejects its mutation and accepts restoration" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
import copy
import pathlib
import runpy
import shutil
import sys

repo, root = map(pathlib.Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
assert api['check_profile'](root) == []
profile = root / 'iso/profile'


def case(name, relative, change):
    path = root / relative
    data = path.read_bytes()
    try:
        change(path)
        errors = api['check_profile'](root)
        assert errors, f'{name}: mutation stayed green'
        print(f'{name}: red ({errors[0]})')
    finally:
        path.write_bytes(data)
    assert api['check_profile'](root) == [], f'{name}: restoration failed'
    print(f'{name}: restored green')


def text(old, new):
    def change(path):
        source = path.read_text()
        assert old in source
        path.write_text(source.replace(old, new, 1))
    return change


pdef = 'iso/profile/profiledef.sh'
for name, old, new in [
    ('P01-boot', "'uefi.systemd-boot'", "'bios.syslinux'"),
    ('P02-arch', 'x86_64', 'aarch64'),
    ('P03-image', 'squashfs', 'erofs'),
    ('P04-compression', "'-comp' 'xz'", "'-comp' 'gzip'"),
    ('P05-config', 'pacman.conf', '/etc/pacman.conf'),
]:
    case(name, pdef, text(old, new))
values = api['parse_profiledef']((profile / 'profiledef.sh').read_text(), [])
for field in api['NAMING_FIELDS']:
    case('P06-name-' + field, pdef,
         text(f'{field}="{values[field]}"', f'{field}="ArchExample"'))
case('P07-title', 'iso/profile/efiboot/loader/entries/01-live.conf',
     text('HyperLab', 'ArchExample'))
case('P08-motd', 'iso/profile/airootfs/etc/motd', text('HyperLab', 'ArchExample'))
case('P09-snapshot', 'iso/profile/pacman.conf', text('archive.archlinux.org', 'example.invalid'))
for level in ['Never', 'Optional', 'PackageOptional', 'TrustAll', 'Required']:
    case('P10-siglevel-' + level, 'iso/profile/pacman.conf',
         text('Required DatabaseOptional', level))
case('P11-repo-siglevel', 'iso/profile/pacman.conf',
     text('[core]', '[core]\nSigLevel = Never'))
case('P12-short-S', 'iso/build-inputs.yml',
     text(api['load_yaml'](root / 'iso/build-inputs.yml')['stage2']['commit'], '1234567'))
case('P13-license', 'iso/profile/LICENSE', lambda p: p.write_text('MIT\n'))
case('P14-origin-missing', 'iso/profile/ORIGIN.tsv',
     lambda p: p.write_text('\n'.join(p.read_text().splitlines()[:-1]) + '\n'))
case('P15-origin-duplicate', 'iso/profile/ORIGIN.tsv',
     lambda p: p.write_text(p.read_text() + p.read_text().splitlines()[1] + '\n'))
case('P16-origin-type', 'iso/profile/ORIGIN.tsv', text('LICENSE\tfile\t-', 'LICENSE\tsymlink\t-'))
case('P17-autologin', 'iso/profile/airootfs/etc/systemd/system/getty@tty1.service.d/autologin.conf',
     text('/usr/bin/agetty', '/root/arch-bootstrap/bootstrap'))
case('P18-hooks', 'iso/profile/airootfs/etc/mkinitcpio.conf.d/archiso.conf',
     text('archiso_loop_mnt', 'archiso_pxe_http'))
case('P19-duplicate-request', 'iso/profile/packages.x86_64',
     lambda p: p.write_text(p.read_text() + 'base\n'))


def yaml_case(name, relative, change):
    def edit(path):
        data = api['load_yaml'](path)
        change(data)
        path.write_text(api['yaml'].safe_dump(data, sort_keys=False))
    case(name, relative, edit)


yaml_case('P20-duplicate-admission', 'iso/admission.yml',
          lambda d: d['packages'].append(copy.deepcopy(d['packages'][0])))
yaml_case('P21-unversioned', 'iso/admission.yml',
          lambda d: d['packages'][0].update(version='latest'))
yaml_case('P22-absent-direct', 'iso/admission.yml',
          lambda d: d.update(packages=[p for p in d['packages'] if p['name'] != 'base']))
for name in ['openssh', 'cloud-init', 'reflector', 'syslinux', 'linux-firmware', 'intel-ucode']:
    case('P23-exclude-' + name, 'iso/profile/packages.x86_64',
         lambda p, name=name: p.write_text(p.read_text() + name + '\n'))
    yaml_case('P24-admission-exclude-' + name, 'iso/admission.yml',
              lambda d, name=name: d['packages'].append(
                  dict(name=name, version='1-1', decision='pending', audit='unreviewed')))
for rel in ['syslinux/test.cfg', 'splash.png', 'airootfs/root/.automated_script.sh',
            'airootfs/etc/ssh/sshd_config', 'airootfs/root/.bash_profile',
            'airootfs/etc/systemd/system/bootstrap.service']:
    path = profile / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('unwanted\n')
    try:
        assert api['check_profile'](root), rel
    finally:
        path.unlink()
    assert api['check_profile'](root) == [], rel
    print('P25-overlay-' + rel + ': red/restored green')
link = profile / 'airootfs/etc/resolv.conf'
target = link.readlink()
link.unlink()
link.symlink_to('../../../../outside')
try:
    assert api['check_profile'](root)
finally:
    link.unlink()
    link.symlink_to(target)
assert api['check_profile'](root) == []
print('P26-link-escape: red/restored green')
PY
}

@test "rendered development identity accepts required archiso paths and kernel parameters" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
from pathlib import Path
import runpy
import sys
repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
profile = root / 'iso/profile'
api['render_profile'](profile, 'development', 'a' * 40, 'b' * 40)
entry = (profile / 'efiboot/loader/entries/01-live.conf').read_text()
fields = dict(line.split(maxsplit=1) for line in entry.splitlines() if line.strip())
assert fields['title'].endswith('development build, unsigned, not a release')
assert fields['options'].split() == api['ENTRY_OPTIONS']
motd = (profile / 'airootfs/etc/motd').read_text()
assert 'a' * 40 in motd and 'b' * 40 in motd
assert 'DEVELOPMENT BUILD, UNSIGNED, NOT A RELEASE' in motd
assert '{{' not in motd + entry
PY
}

@test "UEFI CD-ROM hooks exclude the syslinux memdisk dependency" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
from pathlib import Path
import runpy
import shlex
import sys
repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
path = root / 'iso/profile/airootfs/etc/mkinitcpio.conf.d/archiso.conf'
line = next(line for line in path.read_text().splitlines() if line.startswith('HOOKS='))
hooks = shlex.split(line.removeprefix('HOOKS=(').removesuffix(')'))
assert 'memdisk' not in hooks
original = path.read_bytes()
path.write_text(path.read_text().replace('base udev', 'base udev memdisk'))
assert api['check_profile'](root)
path.write_bytes(original)
assert api['check_profile'](root) == []
PY
}

@test "the live medium masks interactive first-boot setup without setting a timezone" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
from pathlib import Path
import runpy
import sys
repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
mask = root / 'iso/profile/airootfs/etc/systemd/system/systemd-firstboot.service'
assert mask.is_symlink() and str(mask.readlink()) == '/dev/null'
assert not (root / 'iso/profile/airootfs/etc/localtime').exists()
mask.unlink()
assert api['check_profile'](root)
mask.symlink_to('/dev/null')
assert api['check_profile'](root) == []
PY
}

@test "the embedded source refuses stage-two trees and artwork" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
from pathlib import Path
import runpy
import sys
repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
assert api['check_profile'](root) == []
for top in api['STAGE2_TOP']:
    directory = root / top
    directory.mkdir()
    path = directory / 'example.yml'
    path.write_text('stage_two: true\n')
    assert api['check_profile'](root), top
    path.unlink()
    directory.rmdir()
    assert api['check_profile'](root) == []
path = root / 'unreviewed.png'
path.write_bytes(b'fixture artwork')
assert api['check_profile'](root)
path.unlink()
assert api['check_profile'](root) == []
PY
}

@test "profile inputs refuse absence redirection unreadability and duplicate YAML keys" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
import os
from pathlib import Path
import subprocess
import sys
repo, root = map(Path, sys.argv[1:])


def check(expected):
    result = subprocess.run([sys.executable, str(repo / 'iso/build'), '--check-profile', '--root', str(root)],
                            capture_output=True, text=True)
    assert result.returncode == expected, result.stderr


check(0)
for relative in ['iso/build-inputs.yml', 'iso/admission.yml', 'iso/profile/pacman.conf']:
    path = root / relative
    data = path.read_bytes()
    path.unlink()
    check(1)
    outside = root / 'redirected'
    outside.write_bytes(data)
    path.symlink_to(outside)
    check(1)
    path.unlink()
    outside.unlink()
    path.write_bytes(data)
    path.chmod(0)
    check(1)
    path.chmod(0o644)
    check(0)
for relative in ['iso/build-inputs.yml', 'iso/admission.yml']:
    path = root / relative
    data = path.read_bytes()
    path.write_bytes(data + b'\nschema_version: 1\n')
    check(1)
    path.write_bytes(data)
    check(0)
PY
}

@test "exact revision scalars reject trailing line breaks and repeated permissions" {
	python3 - "$REPO" "$FIXTURE" <<'PY'
from pathlib import Path
import runpy
import sys
repo, root = map(Path, sys.argv[1:])
api = runpy.run_path(str(repo / 'iso/build'))
path = root / 'iso/build-inputs.yml'
original = path.read_bytes()
for suffix in ['\n', '\r', '\r\n']:
    data = api['load_yaml'](path)
    data['stage2']['commit'] += suffix
    path.write_text(api['yaml'].safe_dump(data, sort_keys=False))
    assert api['check_profile'](root), repr(suffix)
    path.write_bytes(original)
    assert api['check_profile'](root) == []
profiledef = root / 'iso/profile/profiledef.sh'
original = profiledef.read_bytes()
profiledef.write_text(profiledef.read_text().replace('["/etc/shadow"]="0:0:400"',
    '["/etc/shadow"]="0:0:400"\n  ["/etc/shadow"]="0:0:777"'))
assert api['check_profile'](root)
profiledef.write_bytes(original)
assert api['check_profile'](root) == []
PY
}

@test "mode selection is accepted only by the admission-check action" {
	run python3 "$REPO/iso/build" --check-profile --root "$FIXTURE" --mode release-candidate
	[ "$status" -eq 2 ]
}

@test "the monorepo build records the same commit for both stages" {
	python3 - "$REPO" <<'PY'
from pathlib import Path
import runpy
import sys

root = Path(sys.argv[1])
api = runpy.run_path(str(root / "iso/build"))
inputs = api["load_yaml"](root / "iso/build-inputs.yml")
expected = "a" * 40
assert api["stage2_identity"](inputs, expected, "bootstrap/") == {
    "repository": "https://github.com/Doppiari/Custosphera", "commit": expected,
}
try:
    api["stage2_identity"](inputs, expected, "")
except api["Refusal"]:
    pass
else:
    raise AssertionError("a standalone clone accepted a monorepo build input")
assert inputs["stage2"]["commit"] == "product-revision"
PY
}

@test "bootstrap archives preserve their layout inside a monorepo and exclude all siblings" {
    python3 - "$REPO" "$BATS_TEST_TMPDIR" <<'PYTHON'
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

repo, tmp = map(Path, sys.argv[1:])
builder = repo / "iso/build"
loader = importlib.machinery.SourceFileLoader("iso_builder_archive", str(builder))
spec = importlib.util.spec_from_loader(loader.name, loader)
module = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = module
loader.exec_module(module)


def fixture(name, nested):
    checkout = tmp / name
    checkout.mkdir()
    component = checkout / "bootstrap" if nested else checkout
    (component / "iso/profile").mkdir(parents=True)
    (component / "iso/profile/fixture").write_text("expected")
    (component / "installer").write_text("bootstrap-only")
    # The avatar and its mark, where the component keeps them.
    asset = component / module.PLANNER_ARTWORK
    asset.parent.mkdir(parents=True)
    shutil.copyfile(repo / module.PLANNER_ARTWORK, asset)
    shutil.copyfile(repo / ".gitattributes", component / ".gitattributes")
    if nested:
        (checkout / "evidence").mkdir()
        (checkout / "evidence/preserved").write_text("do not embed")
        (checkout / "inventory.ini").write_text("platform only")
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(checkout), "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Fixture"],
        check=True,
    )
    output = tmp / (name + "-archive")
    commit = module.clean_commit(component)
    module.archive_tree(component, commit, output)
    assert (output / "iso/profile/fixture").read_text() == "expected"
    assert (output / "installer").read_text() == "bootstrap-only"
    assert sorted(p.name for p in output.iterdir()) == [".gitattributes", "installer", "iso", "tools"]
    assert not os.path.lexists(output / module.PLANNER_ARTWORK)
    # The same commit, exported by Git alone, carries the avatar.
    source = subprocess.run(["git", "-C", str(checkout), "archive", "--format=tar", commit],
                            check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(source)) as archive:
        member = archive.extractfile(asset.relative_to(checkout).as_posix())
        assert member.read() == asset.read_bytes()


fixture("standalone", False)
fixture("monorepo", True)
PYTHON
}
