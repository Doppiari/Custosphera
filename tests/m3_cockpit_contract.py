#!/usr/bin/env python3
"""Pin the contract between M3's managed XML and the cockpit surfaces."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/hyperlabctl"
sys.path.insert(0, str(TOOL))

SPEC = "vm-specs/arch-dev-vfio.yml"
START = ["ansible-playbook", "playbooks/vm-start.yml", "-K", "-e", "guest_spec=" + SPEC]
# A Machine that may hold the GPU is started with it or without it by two
# actions of their own (ADR 0019). Each is the managed start plus one choice.
STARTS = {
    "vm.managed-start": START,
    "vm.managed-start-gpu": [*START, "-e", "guest_start_gpu=with"],
    "vm.managed-start-no-gpu": [*START, "-e", "guest_start_gpu=without"],
}


def cli_resolve(action_id):
    """What the installed surfaces receive: the real CLI's answer."""
    return subprocess.run(
        [sys.executable, str(TOOL / "bin/hyperlabctl"), "--repo", str(ROOT), "--json",
         "actions", "--resolve", action_id, "--spec", SPEC],
        capture_output=True, text=True, timeout=60, check=False)


def gpu_start_contract():
    from hyperlabctl.errors import ContractError
    from hyperlabctl.registry import by_id, resolve

    assert (ROOT / SPEC).is_file()
    for action_id, argv in STARTS.items():
        action = by_id(action_id)
        assert action is not None, action_id
        assert action["privileged"] is True, action_id
        assert action["destructive"] is False, action_id
        assert action["target"] == "spec", action_id
        assert action["requires"] == "playbooks/vm-start.yml", action_id
        assert resolve(action_id, repo_root=ROOT, spec=SPEC) == argv, (
            action_id, resolve(action_id, repo_root=ROOT, spec=SPEC))
        answer = cli_resolve(action_id)
        assert answer.returncode == 0, (action_id, answer.stderr)
        assert json.loads(answer.stdout) == argv, (action_id, answer.stdout)
    assert by_id("vm.managed-start-gpu")["label"] == "Start a GPU-capable Machine with the GPU"
    assert by_id("vm.managed-start-no-gpu")["label"] == (
        "Start a GPU-capable Machine without the GPU")

    # The choice is the action's own: no caller can pass or change it, and an
    # id that only resembles a start is no action at all.
    for unknown in ("vm.managed-start-gpus", "vm.managed-start-with-gpu",
                    "vm.managed-start-nogpu", "vm.managed-start-gpu ", "vm.managed-start-"):
        assert by_id(unknown) is None, unknown
        try:
            resolve(unknown, repo_root=ROOT, spec=SPEC)
        except ContractError as exc:
            assert "unknown action" in str(exc), (unknown, exc)
        else:
            raise AssertionError("an unknown action id was resolved: %r" % unknown)
        answer = cli_resolve(unknown)
        assert answer.returncode != 0 and not answer.stdout.strip(), (unknown, answer.stdout)
        assert "unknown action" in answer.stderr, (unknown, answer.stderr)


def main() -> int:
    from hyperlabctl.domainxml import HL, HL_LEGACY, parse_domain
    from hyperlabctl.errors import Unavailable
    from hyperlabctl.registry import by_id

    domain_template = (ROOT / "roles/guest/templates/domain.xml.j2").read_text(encoding="utf-8")
    operations = (TOOL / "hyperlabctl/operations.py").read_text(encoding="utf-8")

    assert 'xmlns:hyperlab="%s"' % HL in domain_template
    assert "M3 lifecycle playbook" in operations

    metadata_attributes = (
        "schema='1' lifecycle='permanent' device-profile='vfio' network-profile='dev'"
    )
    legacy = parse_domain(
        "<domain><name>legacy</name><metadata>"
        "<hyperlab:instance xmlns:hyperlab='%s' %s/>"
        "</metadata><devices/></domain>" % (HL_LEGACY, metadata_attributes)
    )
    assert legacy["managed"] is True
    assert legacy["device_profile"] == "vfio"
    assert legacy["lifecycle"] == "permanent"

    foreign = parse_domain(
        "<domain><metadata><foreign:instance xmlns:foreign='urn:foreign' %s/>"
        "</metadata><devices/></domain>" % metadata_attributes
    )
    assert foreign["managed"] is False

    try:
        parse_domain(
            "<domain><metadata>"
            "<current:instance xmlns:current='%s' %s/>"
            "<legacy:instance xmlns:legacy='%s' %s/>"
            "</metadata><devices/></domain>"
            % (HL, metadata_attributes, HL_LEGACY, metadata_attributes)
        )
    except Unavailable as exc:
        assert "multiple supported HyperLab metadata instances" in str(exc)
    else:
        raise AssertionError("duplicate managed metadata was accepted")

    expected = {
        "vm.create": "playbooks/vm-create.yml",
        "vm.destroy": "playbooks/vm-destroy.yml",
        "vm.validate": "playbooks/vm-validate.yml",
        "vm.managed-start": "playbooks/vm-start.yml",
        "vm.managed-start-gpu": "playbooks/vm-start.yml",
        "vm.managed-start-no-gpu": "playbooks/vm-start.yml",
        "vm.managed-shutdown": "playbooks/vm-shutdown.yml",
        "vm.managed-reboot": "playbooks/vm-reboot.yml",
        "vm.resize": "playbooks/vm-resize-disk.yml",
        "vm.reconfigure": "playbooks/vm-reconfigure.yml",
        "vm.force-stop": "playbooks/vm-stop.yml",
        "vm.power-cycle": "playbooks/vm-power-cycle.yml",
        "vm.reset": "playbooks/vm-reset.yml",
    }
    for action_id, playbook in expected.items():
        action = by_id(action_id)
        assert action is not None
        assert action["privileged"] is True
        assert action["requires"] == playbook
        assert playbook in action["command"]
        assert (ROOT / playbook).is_file()

    assert by_id("vm.destroy")["destructive"] is True
    assert by_id("vm.force-stop")["destructive"] is True
    assert by_id("vm.reset")["destructive"] is True
    assert by_id("vm.resize")["destructive"] is True
    assert by_id("vm.reconfigure")["destructive"] is False
    gpu_start_contract()

    print("M3 cockpit contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
