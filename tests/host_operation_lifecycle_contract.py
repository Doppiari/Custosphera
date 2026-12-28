#!/usr/bin/env python3
"""Exercise the real operation state/storage/locking with inert execution."""
import importlib.util
import multiprocessing
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'roles/host_desktop_common/files/privatestack-operation.py'
PROVISIONER = ROOT / 'roles/host_desktop_common/files/privatestack-machine-provision.py'
sys.path.insert(0, str(ROOT / 'tools/hyperlabctl'))
from hyperlabctl.registry import resolve as registry_resolve  # noqa: E402


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def refused(fn):
    try:
        fn()
    except (ValueError, OSError, TypeError):
        return
    raise AssertionError('unsafe request accepted')


PROMPT = r'''
import sys, termios
tty = open("/dev/tty", "r+b", buffering=0)
attrs = termios.tcgetattr(tty)
attrs[3] &= ~termios.ECHO
termios.tcsetattr(tty, termios.TCSANOW, attrs)
tty.write(b"BECOME password: ")
line = b""
while not line.endswith(b"\n"):
    line += tty.read(1)
tty.write(b"\r\nauthenticated\r\n")
sys.exit(0 if line.strip() == b"fixture-secret" else 9)
'''


def read_until(conn, token, deadline=10):
    seen = b''
    end = time.time() + deadline
    conn.settimeout(0.5)
    while token not in seen and time.time() < end:
        try:
            data = conn.recv(4096)
        except TimeoutError:
            continue
        if not data:
            break
        seen += data
    return seen


def detach_contract(op, root, base):
    """Real PTY: an observer leaving mid-prompt does not interrupt the run."""
    # Settle earlier fixtures: their units stop, recovery marks them final.
    for unit in base.glob('hyperlab-operation-*'):
        unit.unlink()
    op.records(root)
    record = op.launch('vm.managed-reboot', 'one')
    require(record['phase'] == 'dispatched', 'fixture launch refused')
    oid = record['operation_id']
    argv = ['/usr/bin/ansible-playbook', 'playbooks/vm-reboot.yml', '-K']
    record['command_digest'] = op.digest(__import__('json').dumps(argv).encode())
    op.write(root, record)
    op.resolve = lambda action, machine, repo: (argv, record['checkout_identity'],
                                                record['spec_digest'])
    context = multiprocessing.get_context('fork')
    early_input = context.Event()
    def run_prompt():
        real_popen = op.subprocess.Popen
        real_write = op.os.write

        def popen(command, *args, **kwargs):
            require(command == argv, 'the prompt child did not use the reviewed argv')
            return real_popen(['/usr/bin/python3', '-I', '-c', PROMPT], *args, **kwargs)

        # Typing the password keeps the phase: printable bytes cannot submit
        # or end the prompt. A byte that can (here the newline) must find the
        # phase already cleared when it enters the PTY.
        def write(fd, data):
            if (op.os.isatty(fd) and any(byte < 0x20 for byte in data)
                    and op.read(root, oid)['reason'] == 'awaiting-become-password'):
                early_input.set()
            return real_write(fd, data)

        with patch.object(op.subprocess, 'Popen', popen), patch.object(op.os, 'write', write):
            os._exit(op.run(oid))

    worker = context.Process(target=run_prompt)
    worker.start()
    endpoint = op.endpoint(root, oid)
    for _ in range(100):
        if endpoint.exists():
            break
        time.sleep(0.05)
    require(stat.S_ISSOCK(endpoint.lstat().st_mode)
            and stat.S_IMODE(endpoint.lstat().st_mode) == 0o600, 'private observer endpoint')
    first = socket.socket(socket.AF_UNIX)
    first.connect(str(endpoint))
    require(b'BECOME password:' in read_until(first, b'BECOME password:'),
            'prompt not relayed to observer')
    published = op.read(root, oid)['reason'] == 'awaiting-become-password'
    if not published:
        first.close()
        worker.terminate()
        worker.join(10)
    require(published, 'the echo-off host prompt did not publish its phase')
    first.close()  # the operation terminal was closed mid-authentication
    time.sleep(0.5)
    require(worker.is_alive() and op.read(root, oid)['phase'] == 'running',
            'closing the observer interrupted the operation')
    # A real observer process, attached when the operation ends, must report
    # the published result, never the running phase it raced past.
    stdin_r, stdin_w = os.pipe()
    stdout_r, stdout_w = os.pipe()
    observer = os.fork()
    if observer == 0:  # inherits the fixture's unit state
        os.dup2(stdin_r, 0)
        os.dup2(stdout_w, 1)
        os.dup2(stdout_w, 2)
        try:
            op.attach(oid)
        finally:
            os._exit(0)
    os.close(stdin_r)
    os.close(stdout_w)
    time.sleep(0.5)
    second = socket.socket(socket.AF_UNIX)
    second.connect(str(endpoint))
    require(b'BECOME password:' in read_until(second, b'BECOME password:'),
            'reattached observer lost context')
    second.sendall(b'fixture-sec')
    time.sleep(0.5)
    typing_kept = op.read(root, oid)['reason'] == 'awaiting-become-password'
    if not typing_kept:
        second.close()
        worker.terminate()
        worker.join(10)
        os.kill(observer, 9)
    require(typing_kept, 'typing printable password bytes ended the password phase')
    second.sendall(b'ret\n')
    require(b'authenticated' in read_until(second, b'authenticated'), 'input not relayed')
    require(op.read(root, oid)['reason'] != 'awaiting-become-password',
            'the password phase survived input forwarded to the command')
    second.close()
    worker.join(15)
    report = b''
    while chunk := os.read(stdout_r, 65536):
        report += chunk
    os.waitpid(observer, 0)
    os.close(stdout_r)
    os.close(stdin_w)
    require(b'[HyperLab operation succeeded (exit 0)]' in report,
            'observer reported a stale phase: %r' % report[-200:])
    require(not early_input.is_set(), 'the password phase still held when input entered the PTY')
    final = op.read(root, oid)
    require(worker.exitcode == 0 and final['phase'] == 'succeeded' and final['rc'] == 0,
            'reattached operation did not reach a real terminal state')
    require(not endpoint.exists(), 'observer endpoint leaked after completion')
    log = op.transcript(root, oid)
    require(stat.S_IMODE(log.stat().st_mode) == 0o600
            and b'fixture-secret' not in log.read_bytes(), 'transcript leaked secret or mode')
    with patch.object(op.os, 'getuid', return_value=os.getuid() + 1):
        pair = socket.socketpair(socket.AF_UNIX)
        require(not op.peer_is_owner(pair[0]), 'foreign observer accepted')
        for item in pair:
            item.close()


def observer_race_contract(op, base):
    """PTY output and an observer's hangup in one select round.

    Output goes out first; sending to the departed observer fails and
    detaches it. Its own readiness in the same round must then be skipped,
    not treated as a second departure: removing it twice raised, and a
    successful operation was recorded as failed with rc 125.
    """
    master_r, master_w = os.pipe()
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(base / 'race.sock'))
    listener.listen(1)
    listener.setblocking(False)
    peer = socket.socket(socket.AF_UNIX)
    peer.connect(str(base / 'race.sock'))
    rounds = []
    real_select = op.select.select

    def scripted(rlist, wlist, xlist, timeout):
        rounds.append(len(rlist))
        if len(rounds) == 1:
            return [listener], [], []  # the observer attaches
        if len(rounds) == 2:
            require(len(rlist) == 3, 'the observer was not attached')
            peer.close()
            os.write(master_w, b'late output')
            return [rlist[0], rlist[2]], [], []  # PTY first, then the observer
        return real_select(rlist, wlist, xlist, 0)

    child = SimpleNamespace(poll=lambda: None if len(rounds) < 2 else 0)
    log_path = base / 'race.log'
    try:
        with open(log_path, 'wb') as log, patch.object(
                op, 'select', SimpleNamespace(select=scripted)):
            op.relay(child, master_r, listener, log, log_path)
    except (ValueError, OSError) as error:
        raise AssertionError(f'an observer hangup during output broke the relay: {error!r}') from error
    finally:
        listener.close()
        os.close(master_r)
        os.close(master_w)
    require(log_path.read_bytes() == b'late output', 'output lost around an observer hangup')


def usb_contract(op, root, repo, base):
    """Allowing a USB device (ADR 0038) names a device, never a Machine.

    The target carries the vendor:product the operator saw, so the playbook
    can refuse a different device plugged into the same port meanwhile.
    """
    for scope in ('once', 'permanent'):
        target = f'usb:1-3.4:{scope}:0781:5581'
        argv, _, pinned = op.resolve('usb.allow', target, repo)
        require(argv == ['/usr/bin/ansible-playbook', 'playbooks/host-usb-allow.yml', '-K',
                         '-e', 'host_usb_allow_port=1-3.4', '-e', f'host_usb_allow_scope={scope}',
                         '-e', 'host_usb_allow_device=0781:5581'],
                'the USB allow command is not the reviewed playbook: %r' % argv)
        require(pinned == op.digest(target.encode()), 'the USB target is not pinned')
    for target in ('usb:usb1:once:0781:5581', 'usb:1-2:always:0781:5581', 'usb:1-2',
                   'usb:1-2:once:0781:5581:x', 'usb:1-2 :once:0781:5581',
                   'usb:1-2:once:0781:5581\n', 'usb:-1-2:once:0781:5581', 'usb::once:0781:5581',
                   'usb:1-٢:once:0781:5581', 'one', 'usb:1-2:once:' + 'x' * 70, '',
                   'USB:1-2:once:0781:5581',
                   # Without the device, or with a malformed one, the allow
                   # would be bound to the port only.
                   'usb:1-2:once', 'usb:1-2:permanent', 'usb:1-2:once:0781',
                   'usb:1-2:once:0781:558', 'usb:1-2:once:0781:558A', 'usb:1-2:once:0781-5581',
                   'usb:1-2:once:07815581', 'usb:1-2:once::5581', 'usb:1-2:once:0781:5581 '):
        refused(lambda target=target: op.resolve('usb.allow', target, repo))
        refused(lambda target=target: op.launch('usb.allow', target))
    # A machine action never accepts a USB target, nor the reverse.
    refused(lambda: op.resolve('vm.managed-start', 'usb:1-2:once:0781:5581', repo))
    refused(lambda: op.resolve('usb.allow', 'two', repo))

    record = op.launch('usb.allow', 'usb:1-2:once:0781:5581')
    require(record['phase'] == 'dispatched' and record['action_id'] == 'usb.allow'
            and record['machine'] == 'usb:1-2:once:0781:5581',
            'USB allow not launched as a durable operation')
    require(record['spec_digest'] == op.digest(b'usb:1-2:once:0781:5581'),
            'USB record does not pin its target')
    # One allow per port at a time, whatever its scope or device; another
    # port is free.
    for busy in ('usb:1-2:permanent:0781:5581', 'usb:1-2:once:1234:abcd'):
        require(op.launch('usb.allow', busy)['reason'] == 'operation-in-progress',
                'a second allow of the same port was not refused: %s' % busy)
    other = op.launch('usb.allow', 'usb:1-2.1:once:1234:abcd')
    require(other['phase'] == 'dispatched', 'another port was held by the first allow')
    executed = []

    class Child:
        def __init__(self, argv, **kwargs):
            executed.append(argv)

        def wait(self, **kwargs):
            return 0

        def poll(self):
            return 0

    with patch.object(op.subprocess, 'Popen', Child):
        require(op.run(record['operation_id']) == 0, 'USB allow run failed')
    require(executed == [['/usr/bin/ansible-playbook', 'playbooks/host-usb-allow.yml', '-K',
                          '-e', 'host_usb_allow_port=1-2', '-e', 'host_usb_allow_scope=once',
                          '-e', 'host_usb_allow_device=0781:5581']],
            'the runner did not execute the reviewed USB command: %r' % executed)
    # A record whose target was changed after launch never runs, whether its
    # scope or its device was changed.
    for retarget in ('usb:1-2.1:permanent:1234:abcd', 'usb:1-2.1:once:0781:5581'):
        tampered = op.read(root, other['operation_id'])
        tampered.update(machine=retarget, phase='dispatched', reason='execution-dispatched',
                        rc=None)
        op.write(root, tampered)
        with patch.object(op.subprocess, 'Popen', side_effect=AssertionError('retargeted allow ran')):
            op.run(other['operation_id'])
        require(op.read(root, other['operation_id'])['phase'] == 'failed',
                'a retargeted USB allow was executed: %s' % retarget)
    for item in (record, other):
        (base / item['unit']).unlink()


def clock_step_contract(op, root, base):
    """A clock corrected backwards blocks no operation (problems/host-clock-was-never-set.md).

    The host's time client may step the clock while an operation runs. The
    record keeps its order: every transition is later than the one before,
    which is also how the shell knows that it is new.
    """
    started = op.launch('vm.managed-start', 'two')
    (base / started['unit']).unlink()
    with patch.object(op.time, 'time', lambda now=time.time: now() - 3600):
        listed = [op.recover(root, op.read(root, started['operation_id']))]
        require(listed[0]['phase'] == 'interrupted', 'a clock step back left an ended operation running')
        require(listed[0]['updated_at'] > started['updated_at'], 'a transition is not later than the one before')
        require(op.read(root, started['operation_id']) == listed[0], 'the transition was not recorded')
        again = op.launch('vm.managed-start', 'two')
        require(again['phase'] == 'dispatched', 'a clock step back refused the next launch')
        (base / again['unit']).unlink()
        op.recover(root, op.read(root, again['operation_id']))

    # The same while the command runs: however it ends, the end is recorded.
    for rc, phase in ((0, 'succeeded'), (7, 'failed')):
        record = op.launch('vm.managed-start', 'two')
        running = []

        class Child:
            def __init__(self, argv, seen=running, oid=record['operation_id'], **kwargs):
                seen.append(op.read(root, oid))

            def wait(self, code=rc, **kwargs):
                return code

            def poll(self):
                return 0

        with patch.object(op.subprocess, 'Popen', Child), \
                patch.object(op.time, 'time', lambda now=time.time: now() - 3600):
            op.run(record['operation_id'])
        ended = op.read(root, record['operation_id'])
        require(ended['phase'] == phase and ended['rc'] == rc, 'a clock step back lost how an operation ended: '
                '%s' % ended['phase'])
        require(record['updated_at'] < running[0]['updated_at'] < ended['updated_at'],
                'the end of an operation is not later than its start')
        (base / record['unit']).unlink()


def provision_contract(op, root, repo, specs, fake_cli):
    """machine.provision runs exactly [provisioner, NAME] on NAME's projection.

    The registry's answer is the real one; the cases below replace it with
    what a changed resolver could answer, and each must be refused.
    """
    argv, _, spec_hash = op.resolve('machine.provision', 'made-01', repo)
    require(argv == ['/usr/local/bin/privatestack-machine-provision', 'made-01']
            and argv == [op.PROVISION, 'made-01'],
            'provisioning command is not exactly the reviewed provisioner and NAME: %r' % argv)
    require(spec_hash == op.digest((repo / 'vm-specs/.generated/made-01.yml').read_bytes()),
            'provisioning does not pin the projected spec')
    # A checked-in fixture spec is never provisioned, whatever it is named.
    refused(lambda: op.resolve('machine.provision', 'two', repo))
    answers = {
        'extra argument': [op.PROVISION, 'made-01', '--verbose'],
        'option before the name': [op.PROVISION, '-x', 'made-01'],
        'the old spec form': [op.PROVISION, '--spec', 'vm-specs/.generated/made-01.yml', 'made-01'],
        'another Machine': [op.PROVISION, 'made-02'],
        'no Machine': [op.PROVISION],
        'relative provisioner': ['privatestack-machine-provision', 'made-01'],
        'another program': ['/usr/bin/python3', 'made-01'],
        'a playbook': ['ansible-playbook', 'playbooks/vm-create.yml', '-K', '-e',
                       'guest_spec=vm-specs/.generated/made-01.yml'],
    }
    for label, answer in answers.items():
        def changed(root_arg, *args, answer=answer):
            if args[:3] == ('actions', '--resolve', 'machine.provision'):
                return list(answer)
            return fake_cli(root_arg, *args)
        with patch.object(op, 'cli', changed):
            try:
                op.resolve('machine.provision', 'made-01', repo)
            except ValueError as error:
                require(str(error) == 'invalid-reviewed-command',
                        '%s refused for the wrong reason: %s' % (label, error))
            else:
                raise AssertionError('the runner accepted a provisioning command with %s' % label)
    # Verifying an existing Machine is exactly the CLI's verify-existing on
    # that Machine's own projection; nothing a changed resolver answers
    # instead is run.
    # The pane's Verify records the earlier steps as set up by hand when
    # every check passes (ADR 0073); that is the one form the runner runs.
    argv, _, spec_hash = op.resolve('machine.verify-existing', 'made-01', repo)
    require(argv == ['/usr/local/bin/hyperlabctl', 'machine', 'verify-existing', 'made-01',
                     '--asserted-earlier-steps'],
            'verification command is not exactly the reviewed CLI, NAME and assertion: %r' % argv)
    require(spec_hash == op.digest((repo / 'vm-specs/.generated/made-01.yml').read_bytes()),
            'verification does not pin the projected spec')
    answers = {
        'extra argument': [op.CLI, 'machine', 'verify-existing', 'made-01', '--asserted-earlier-steps',
                           '--json'],
        'no assertion': [op.CLI, 'machine', 'verify-existing', 'made-01'],
        'another Machine': [op.CLI, 'machine', 'verify-existing', 'made-02', '--asserted-earlier-steps'],
        'the provisioning check': [op.CLI, 'machine', 'verify-provisioning', 'made-01'],
        'relative CLI': ['hyperlabctl', 'machine', 'verify-existing', 'made-01'],
        'the provisioner': [op.PROVISION, 'made-01'],
        'a playbook': ['ansible-playbook', 'playbooks/vm-validate.yml', '-K', '-e',
                       'guest_spec=vm-specs/.generated/made-01.yml'],
    }
    for label, answer in answers.items():
        def verifying(root_arg, *args, answer=answer):
            if args[:3] == ('actions', '--resolve', 'machine.verify-existing'):
                return list(answer)
            return fake_cli(root_arg, *args)
        with patch.object(op, 'cli', verifying):
            try:
                op.resolve('machine.verify-existing', 'made-01', repo)
            except ValueError as error:
                require(str(error) == 'invalid-reviewed-command',
                        '%s refused for the wrong reason: %s' % (label, error))
            else:
                raise AssertionError('the runner accepted a verification command with %s' % label)

    # Closing access is exactly the CLI's close-access on that Machine's own
    # projection; the CLI itself runs only the provisioner's reviewed step.
    argv, _, spec_hash = op.resolve('machine.close-access', 'made-01', repo)
    require(argv == ['/usr/local/bin/hyperlabctl', 'machine', 'close-access', 'made-01'],
            'close-access command is not exactly the reviewed CLI and NAME: %r' % argv)
    require(spec_hash == op.digest((repo / 'vm-specs/.generated/made-01.yml').read_bytes()),
            'close-access does not pin the projected spec')
    answers = {
        'extra argument': [op.CLI, 'machine', 'close-access', 'made-01', '--json'],
        'another Machine': [op.CLI, 'machine', 'close-access', 'made-02'],
        'relative CLI': ['hyperlabctl', 'machine', 'close-access', 'made-01'],
        'the verification': [op.CLI, 'machine', 'verify-existing', 'made-01', '--asserted-earlier-steps'],
        'the playbook itself': ['ansible-playbook', '-i', 'inventory.ini', '-i', '/run/user/1000/made-01.ini',
                                'playbooks/guest-close-access.yml'],
    }
    for label, answer in answers.items():
        def closing(root_arg, *args, answer=answer):
            if args[:3] == ('actions', '--resolve', 'machine.close-access'):
                return list(answer)
            return fake_cli(root_arg, *args)
        with patch.object(op, 'cli', closing):
            try:
                op.resolve('machine.close-access', 'made-01', repo)
            except ValueError as error:
                require(str(error) == 'invalid-reviewed-command',
                        '%s refused for the wrong reason: %s' % (label, error))
            else:
                raise AssertionError('the runner accepted a close-access command with %s' % label)

    # The other actions keep their reviewed playbook commands.
    argv, _, _ = op.resolve('vm.managed-start', 'made-01', repo)
    require(argv == ['/usr/bin/ansible-playbook', 'playbooks/vm-start.yml', '-K',
                     '-e', 'guest_spec=vm-specs/.generated/made-01.yml'],
            'a managed start of a created Machine changed: %r' % argv)

    provision = op.launch('machine.provision', 'made-01')
    require(provision['phase'] == 'dispatched' and provision['action_id'] == 'machine.provision',
            'provisioning not launched as a durable operation')
    record = op.read(root, provision['operation_id'])
    require(record['command_digest'] == op.digest(
        __import__('json').dumps([op.PROVISION, 'made-01']).encode()),
        'the record does not pin the exact provisioning command')
    # Between launch and run the spec changes: a durable failure, no child.
    (repo / 'vm-specs/.generated/made-01.yml').write_text('name: made-01\nchanged: true\n')
    with patch.object(op.subprocess, 'Popen', side_effect=AssertionError('drifted spec ran')):
        require(op.run(provision['operation_id']) == 1, 'a drifted provisioning reported success')
    final = op.read(root, provision['operation_id'])
    require(final['phase'] == 'failed' and final['reason'] == 'execution-unavailable'
            and final['rc'] == 125,
            'a spec changed after launch was provisioned: %r' % final)
    (repo / 'vm-specs/.generated/made-01.yml').write_text('name: made-01\n')


# A Machine that may hold the GPU is started with it or without it by two
# actions of their own; each is the managed start plus that one choice.
STARTS = {'vm.managed-start': [],
          'vm.managed-start-gpu': ['-e', 'guest_start_gpu=with'],
          'vm.managed-start-no-gpu': ['-e', 'guest_start_gpu=without']}


def gpu_start_contract(op, root, repo, base):
    """A start with or without the GPU is a start of that Machine (ADR 0019).

    The choice is part of the reviewed command of its action, never an
    argument. Whichever of the three starts was used, one Machine has one
    unfinished start: a second is refused, also with another choice.
    """
    for unit in base.glob('hyperlab-operation-*'):
        unit.unlink()
    op.records(root)

    def reviewed(machine, action):
        return ['/usr/bin/ansible-playbook', 'playbooks/vm-start.yml', '-K',
                '-e', f'guest_spec=vm-specs/{machine}.yml', *STARTS[action]]

    for action in STARTS:
        require(op.ACTIONS.get(action) == 'start',
                '%s is not recorded as a start: %r' % (action, op.ACTIONS.get(action)))
        argv, _, _ = op.resolve(action, 'one', repo)
        require(argv == reviewed('one', action),
                '%s is not its reviewed start command: %r' % (action, argv))
    for unknown in ('vm.managed-start-gpus', 'vm.managed-start-with-gpu',
                    'vm.managed-start-nogpu', 'vm.managed-start-gpu ', 'vm.managed-start-'):
        for request in (lambda unknown=unknown: op.resolve(unknown, 'one', repo),
                        lambda unknown=unknown: op.launch(unknown, 'one')):
            try:
                request()
            except ValueError as error:
                require(str(error) == 'unsupported-action',
                        '%r refused for the wrong reason: %s' % (unknown, error))
            else:
                raise AssertionError('the launcher accepted the action %r' % unknown)

    executed = []

    class Child:
        def __init__(self, argv, **kwargs):
            executed.append(argv)

        def wait(self, **kwargs):
            return 0

        def poll(self):
            return 0

    for first in STARTS:
        held = op.launch(first, 'one')
        require(held['phase'] == 'dispatched' and held['action_id'] == first
                and held['machine'] == 'one', '%s was not launched: %r' % (first, held))
        for second in STARTS:
            again = op.launch(second, 'one')
            require(again['phase'] == 'refused' and again['reason'] == 'operation-in-progress'
                    and again['operation_id'] == held['operation_id'],
                    'while %s of a Machine is unfinished, %s of it was not refused: %r'
                    % (first, second, again))
        # Another Machine is not held by it.
        free = op.launch(first, 'two')
        require(free['phase'] == 'dispatched', 'a start of one Machine held another: %r' % free)
        (base / free['unit']).unlink()
        require(op.recover(root, op.read(root, free['operation_id']))['phase'] == 'interrupted',
                'an ended start of the other Machine stayed unfinished')
        # The runner executes the command pinned at the launch, choice included.
        executed.clear()
        with patch.object(op.subprocess, 'Popen', Child):
            require(op.run(held['operation_id']) == 0, '%s did not run' % first)
        require(executed == [reviewed('one', first)],
                'the runner did not execute the reviewed %s: %r' % (first, executed))
        require(op.read(root, held['operation_id'])['phase'] == 'succeeded',
                '%s was not recorded as finished' % first)
        (base / held['unit']).unlink()

    # The record is an observation: changing its action after the launch
    # cannot turn one start into another, the pinned command no longer matches.
    for launched in STARTS:
        for claimed in STARTS:
            if claimed == launched:
                continue
            record = op.launch(launched, 'two')
            op.write(root, dict(op.read(root, record['operation_id']), action_id=claimed))
            with patch.object(op.subprocess, 'Popen',
                              side_effect=AssertionError('a start changed after its launch ran')):
                require(op.run(record['operation_id']) == 1,
                        '%s recorded as %s reported success' % (launched, claimed))
            final = op.read(root, record['operation_id'])
            require(final['phase'] == 'failed' and final['reason'] == 'execution-unavailable'
                    and final['rc'] == 125,
                    '%s launched and then recorded as %s was executed: %r'
                    % (launched, claimed, final))
            (base / record['unit']).unlink()


def stop_deadline_contract(op, root, base):
    """How long a stopped operation's command gets before it is killed.

    Every action keeps three seconds, except machine.provision: the
    provisioner first stops its own playbook and removes the password hash
    file, and the runner must wait longer than that takes.
    """
    for unit in base.glob('hyperlab-operation-*'):
        unit.unlink()
    op.records(root)
    spec = importlib.util.spec_from_file_location('provisioner', PROVISIONER)
    provisioner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(provisioner)
    targets = dict.fromkeys(op.ACTIONS, 'one')
    targets.update({'machine.provision': 'made-01', 'machine.verify-existing': 'made-01',
                    'machine.close-access': 'made-01', 'usb.allow': 'usb:1-9:once:0781:5581'})
    seen = {}
    stubborn = []
    for action, target in targets.items():
        record = op.launch(action, target)
        require(record['phase'] == 'dispatched', 'fixture launch of %s refused: %r' % (action, record))
        stubborn.clear()

        class Stubborn:
            """Stopped while it runs, it outlives every deadline it is given."""
            def __init__(self, argv, **kwargs):
                self.timeouts, self.killed, self.polled = [], False, False
                stubborn.append(self)

            def poll(self):
                if not self.polled:
                    self.polled = True
                    os.kill(os.getpid(), signal.SIGTERM)
                return -9 if self.killed else None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                if self.killed:
                    return -9
                self.timeouts.append(timeout)
                raise subprocess.TimeoutExpired('stubborn', timeout)

            def kill(self):
                self.killed = True

        with patch.object(op.subprocess, 'Popen', Stubborn):
            op.run(record['operation_id'])
        final = op.read(root, record['operation_id'])
        require(len(stubborn) == 1 and stubborn[0].killed and final['phase'] == 'interrupted',
                '%s was not stopped, killed and recorded: %r' % (action, final))
        seen[action] = stubborn[0].timeouts
        (base / record['unit']).unlink()
    require(seen == {action: [3] for action in op.ACTIONS if action != 'machine.provision'}
            | {'machine.provision': [op.PROVISION_STOP_GRACE]},
            'stop deadlines changed: %r' % seen)
    # Its whole escalation, then the kill and the removal, fits in the wait.
    require(op.PROVISION_STOP_GRACE >= provisioner.PLAYBOOK_GRACE + 10,
            'the runner may kill the provisioner before it removes the hash file: %s s for %s s'
            % (op.PROVISION_STOP_GRACE, provisioner.PLAYBOOK_GRACE))


def main():
    spec = importlib.util.spec_from_file_location('operation', SOURCE)
    op = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(op)
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        runtime = base / 'runtime'
        runtime.mkdir(mode=0o700)
        repo = base / 'repo'
        (repo / 'vm-specs').mkdir(parents=True)
        (repo / 'playbooks').mkdir()
        for name in ('start', 'shutdown', 'reboot', 'stop', 'power-cycle', 'reset', 'create', 'validate'):
            (repo / f'playbooks/vm-{name}.yml').write_text('---\n')
        (repo / 'playbooks/workbench-seal.yml').write_text('---\n')
        (repo / 'playbooks/host-usb-allow.yml').write_text('---\n')
        (repo / 'playbooks/guest-close-access.yml').write_text('---\n')
        for machine in ('one', 'two'):
            (repo / f'vm-specs/{machine}.yml').write_text(f'name: {machine}\n')
        (repo / 'vm-specs/.generated').mkdir()
        (repo / 'vm-specs/.generated/made-01.yml').write_text('name: made-01\n')
        specs = {'one': 'vm-specs/one.yml', 'two': 'vm-specs/two.yml',
                 'made-01': 'vm-specs/.generated/made-01.yml'}
        pointer = base / 'pointer'
        pointer.write_text(str(repo))
        op.POINTER = pointer
        calls = []

        def fake_cli(root, *args):
            require(root == repo, 'checkout escaped')
            if args == ('compose', 'list'):
                return [{'path': path, 'spec': {'name': name}} for name, path in specs.items()]
            require(args[:2] == ('actions', '--resolve'), 'unreviewed lookup')
            if args[2] == 'usb.allow':
                require(len(args) == 9 and args[3] == '--usb-port' and args[5] == '--usb-scope'
                        and args[7] == '--usb-device',
                        'a USB allow was resolved with something other than its port, '
                        'scope and device')
                return registry_resolve(args[2], repo_root=repo, usb_port=args[4],
                                        usb_scope=args[6], usb_device=args[8])
            return registry_resolve(args[2], repo_root=repo, spec=args[4], domain=args[6])

        def fake_call(argv, **kwargs):
            if argv[0] == '/usr/bin/systemctl' and 'list-units' in argv:
                return SimpleNamespace(returncode=0, stdout=''.join(
                    item.name + '.service loaded active running Fixture\n'
                    for item in base.glob('hyperlab-operation-*')))
            calls.append(argv)
            require(argv[0] == '/usr/bin/systemd-run', 'unexpected process')
            unit = next(a.split('=', 1)[1] for a in argv if a.startswith('--unit='))
            (base / unit).write_text('active')
            return SimpleNamespace(returncode=0)

        original_unit_active = op.unit_active
        op.cli = fake_cli
        op.call = fake_call
        op.unit_active = lambda unit: (base / unit).exists()
        with patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime)}):
            root = op.directory()
            with patch.object(op, 'call', return_value=SimpleNamespace(
                    returncode=0, stdout='LoadState=not-found\nActiveState=inactive\n')):
                require(not original_unit_active('hyperlab-operation-' + 'a' * 32),
                        'missing unit counted active')
            with patch.object(op, 'call', return_value=SimpleNamespace(returncode=1, stdout='')):
                refused(lambda: original_unit_active('hyperlab-operation-' + 'a' * 32))
            require(stat.S_IMODE(root.stat().st_mode) == 0o700, 'directory mode')
            refused(lambda: op.launch('vm.create', 'one'))
            refused(lambda: op.launch('vm.managed-start', 'missing'))
            with patch.object(sys, 'argv', ['runner', 'launch', '--argv-json', '[]']):
                refused(op.main)

            record = op.launch('vm.managed-start', 'one')
            oid = record['operation_id']
            require(len(oid) == 32 and op.identity(oid), 'random id shape')
            path = root / (oid + '.json')
            require(stat.S_IMODE(path.stat().st_mode) == 0o600, 'record mode')
            require(record['phase'] == 'dispatched', 'dispatch phase')
            require(op.launch('vm.managed-start', 'one')['reason'] == 'operation-in-progress',
                    'duplicate not refused')
            other = op.launch('vm.managed-start', 'two')
            require(other['operation_id'] != oid, 'independent operation id')
            command = calls[0]
            require('--user' in command and '--collect' in command
                    and '/usr/bin/env' in command and '-i' in command
                    and '--unit=hyperlab-operation-' + oid in command,
                    'operation not in independent user unit')
            require(command[-3:] == [op.SELF, 'run', oid], 'terminal command changed')
            # The operation unit owns execution; no terminal lives in it.
            require('/usr/bin/foot' not in command, 'terminal owns the operation unit')
            view = calls[1]
            require(view[0] == '/usr/bin/systemd-run' and '/usr/bin/foot' in view
                    and view[-3:] == [op.SELF, 'attach', oid], 'observer view missing')
            view_unit = next(a.split('=', 1)[1] for a in view if a.startswith('--unit='))
            require(not view_unit.startswith('hyperlab-operation-')
                    and 'hyperlab-operation' not in view_unit
                    and oid in view_unit, 'view unit collides with operation inventory')
            require('one' not in record['unit'], 'machine leaked into unit name')

            saved = path.read_bytes()
            path.unlink()
            refused(lambda: op.records(root))
            refused(lambda: op.launch('vm.managed-start', 'one'))
            path.write_bytes(saved)
            path.chmod(0o600)

            # Atomic replacement preserves the old record if publication fails.
            before = path.read_bytes()
            with patch.object(op.os, 'replace', side_effect=OSError('fixture')):
                refused(lambda: op.transition(root, record, 'running', 'authentication-or-execution'))
            require(path.read_bytes() == before and not list(root.glob('.record-*')),
                    'failed publication damaged old record or leaked temporary file')
            path.chmod(0o644)
            refused(lambda: op.read(root, oid))
            path.chmod(0o600)
            with patch.object(op.os, 'getuid', return_value=os.getuid() + 1):
                refused(lambda: op.read(root, oid))
            path.unlink()
            path.symlink_to(root / (other['operation_id'] + '.json'))
            refused(lambda: op.read(root, oid))
            path.unlink()
            op.write(root, record)
            path.write_text('{}')
            refused(lambda: op.read(root, oid))
            op.write(root, record)

            executed = []
            class Child:
                def __init__(self, argv, **kwargs):
                    executed.append(argv)
                    require(argv == ['/usr/bin/ansible-playbook', 'playbooks/vm-start.yml',
                                     '-K', '-e', 'guest_spec=vm-specs/one.yml'],
                            'runner did not execute complete reviewed registry command')
                    require(op.read(root, oid)['phase'] == 'running', 'running not durable')
                def wait(self, **kwargs):
                    return 0
                def poll(self):
                    return 0

            with patch.object(op.subprocess, 'Popen', Child):
                require(op.run(oid) == 0, 'success run failed')
            require(op.read(root, oid)['phase'] == 'succeeded', 'success not recorded')
            with patch.object(op.subprocess, 'Popen', side_effect=AssertionError('replayed')):
                require(op.run(oid) == 1, 'replayed terminal record')
            require(op.read(root, oid)['phase'] == 'succeeded', 'replay overwrote result')

            for rc in (7,):
                record = op.launch('vm.managed-start', 'one')
                oid = record['operation_id']
                with patch.object(Child, 'wait', return_value=rc), patch.object(op.subprocess, 'Popen', Child):
                    op.run(oid)
                require(op.read(root, oid)['rc'] == rc
                        and op.read(root, oid)['phase'] == 'failed', 'failure rc lost')

            # Stopping the unit interrupts; a hangup never does.
            for sig, expected in ((signal.SIGTERM, 'interrupted'), (signal.SIGHUP, 'succeeded')):
                record = op.launch('vm.managed-start', 'one')
                oid = record['operation_id']
                def interrupt(*args, signal_number=sig, **kwargs):
                    os.kill(os.getpid(), signal_number)
                    return 0
                with patch.object(Child, 'wait', interrupt), patch.object(op.subprocess, 'Popen', Child):
                    op.run(oid)
                require(op.read(root, oid)['phase'] == expected,
                        'signal %s recorded as %s' % (sig, op.read(root, oid)['phase']))

            (base / other['unit']).unlink()
            require(op.recover(root, op.read(root, other['operation_id']))['phase'] == 'interrupted',
                    'inactive unit was not interrupted')

            # flock shared by independent UI callers: exactly one winner.
            context = multiprocessing.get_context('fork')
            queue = context.Queue()
            def contender():
                queue.put(op.launch('vm.managed-start', 'one')['phase'])
            workers = [context.Process(target=contender) for _ in range(6)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(10)
                require(worker.exitcode == 0, 'concurrent launch hung')
            results = [queue.get(timeout=2) for _ in workers]
            require(results.count('dispatched') == 1 and results.count('refused') == 5,
                    'duplicate concurrent winners')

            # Re-resolution refuses changed context before any command starts.
            tampered = op.launch('vm.managed-start', 'two')
            tampered['command_digest'] = '0' * 64
            op.write(root, tampered)
            with patch.object(op.subprocess, 'Popen', side_effect=AssertionError('tampered execution')):
                op.run(tampered['operation_id'])
            require(op.read(root, tampered['operation_id'])['phase'] == 'failed',
                    'context drift did not leave a durable failure')
            for action in op.ACTIONS:
                if action == 'machine.verify-existing':
                    refused(lambda: op.resolve('machine.verify-existing', 'two', repo))
                    argv, _, _ = op.resolve(action, 'made-01', repo)
                    require(argv == [op.CLI, 'machine', 'verify-existing', 'made-01', '--asserted-earlier-steps'],
                            'verification left its reviewed command')
                    continue
                if action == 'machine.close-access':
                    refused(lambda: op.resolve('machine.close-access', 'two', repo))
                    argv, _, _ = op.resolve(action, 'made-01', repo)
                    require(argv == [op.CLI, 'machine', 'close-access', 'made-01'],
                            'close-access left its reviewed command')
                    continue
                if action in ('machine.provision', 'usb.allow'):
                    continue
                argv, _, _ = op.resolve(action, 'two', repo)
                require(argv[0] == '/usr/bin/ansible-playbook' and '-K' in argv,
                        'lifecycle action lost reviewed binary/authentication')
            # A Workbench seal names only the candidate's own domain.
            argv, _, _ = op.resolve('workbench.seal', 'two', repo)
            require(argv == ['/usr/bin/ansible-playbook', 'playbooks/workbench-seal.yml', '-K',
                             '-e', 'workbench_domain=two'],
                    'the seal command is not the reviewed playbook: %r' % argv)
            provision_contract(op, root, repo, specs, fake_cli)

            clock_step_contract(op, root, base)
            usb_contract(op, root, repo, base)
            gpu_start_contract(op, root, repo, base)
            stop_deadline_contract(op, root, base)

            # A view that cannot open never fails or cancels the operation.
            viewless = op.launch('vm.managed-start', 'two')
            (base / viewless['unit']).unlink()
            op.write(root, op.transition(root, op.read(root, viewless['operation_id']),
                                         'interrupted', 'unit-inactive'))
            op.call = lambda argv, **kwargs: (SimpleNamespace(returncode=1)
                if argv[0] == '/usr/bin/systemd-run' and '/usr/bin/foot' in argv
                else fake_call(argv, **kwargs))
            result = op.launch('vm.managed-start', 'two')
            require(result['phase'] == 'dispatched', 'view failure changed operation state')
            (base / result['unit']).unlink()
            op.write(root, op.transition(root, op.read(root, result['operation_id']),
                                         'interrupted', 'unit-inactive'))

            # Early systemd-run failure still leaves a final record.
            op.call = lambda argv, **kwargs: (SimpleNamespace(returncode=1)
                if argv[0] == '/usr/bin/systemd-run' else fake_call(argv, **kwargs))
            result = op.launch('vm.managed-start', 'two')
            require(result['phase'] == 'failed' and result['reason'] == 'execution-launch-failed',
                    'early launch failure not durable')
            op.call = fake_call

            observer_race_contract(op, base)
            detach_contract(op, root, base)
            # No automatic backend lock cleanup is part of this helper.
            source = SOURCE.read_text()
            require('shell=True' not in source and 'eval(' not in source
                    and 'rmtree' not in source and 'rmdir' not in source
                    and '--argv-json' not in source, 'generic execution or lock removal')
    print('HyperLab operation lifecycle contract: OK')


if __name__ == '__main__':
    main()
