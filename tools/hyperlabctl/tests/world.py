"""A whole fake host in a temp directory: repo, sysfs, proc, run state, virsh."""

import atexit
import os
import tempfile
import shutil
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hyperlabctl.config import Config, Context
from hyperlabctl.runner import RecordedRunner

GROUP_VARS = {
    "identity.yml": """---
admin_user: sid
host_hostname: hypervisor-01
""",
    "hardware.yml": """---
host_profile: auto
host_profiles:
  nitro-3060:
    label: Acer Nitro 5 / RTX 3060 Mobile
    vfio_ids:
      - "10de:2520"
      - "10de:228e"
    memory:
      host_reserved_mb: 2048
      qemu_overhead_per_domain_mb: 512
      services_reserved_mb: 0
      vfio_fixed_overhead_mb: 256
      max_auto_memory_mb: 6144
""",
    "networks.yml": """---
network_domains:
  - name: clean
  - name: dirty
  - name: dev
  - name: lab
  - name: services
gpu_trust_levels:
  clean: 3
  dev: 2
  dirty: 1
  lab: 0
gpu_domain_profiles:
  win11clean-valley: clean
""",
    "storage.yml": """---
hyperlab_root: HYPERLAB_ROOT
""",
}

DOMAIN_XML = """<domain type='kvm'>
  <name>{name}</name>
  {metadata}
  <memory unit='KiB'>{kib}</memory>
  <devices>
    <interface type='network'><source network='{net}'/></interface>
    {hostdev}
  </devices>
</domain>"""

HOSTDEV = """<hostdev mode='subsystem' type='pci'>
      <source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source>
    </hostdev>"""


HEARTBEAT_TIMEOUT = "event loop timed out\nevents received: 0\n"

VIRSH = ["/usr/bin/virsh", "-c", "qemu:///system", "-q"]


def event_output(*lines):
    """What `virsh event --all` prints for events it received: rc 0."""
    return (0, "".join(line + "\n" for line in lines)
            + "events received: %d\n" % len(lines))


def after_events(ctx, *changes):
    """Replay `changes` one per `virsh event` call: the host the next read sees.

    Each change is a dict argv-tail -> recorded value, registered right after
    the event call returns, so the read that follows a wake-up sees the new
    state and the read before it saw the old one. The key "then" holds a
    callable that changes the fixture tree at the same moment.
    """
    runner = ctx.runner
    pending = list(changes)
    original = runner.run

    def run(argv, **kwargs):
        result = original(argv, **kwargs)
        if "event" in argv and pending:
            for tail, value in pending.pop(0).items():
                if tail == "then":
                    value()
                else:
                    runner.register(VIRSH + list(tail), value)
        return result

    runner.run = run
    return ctx


def managed_metadata(
    network,
    device="standard",
    namespace="https://github.com/importriri/hyperlab-ansible/hyperlab/1",
    *,
    product_machine=False,
    gpu_handoff_profile=None,
    image_sha256=None,
):
    extras = []

    if product_machine:
        extras.append(
            " product-machine='true'"
        )

    if gpu_handoff_profile is not None:
        extras.append(
            " gpu-handoff-profile='%s'"
            % gpu_handoff_profile
        )

    if image_sha256 is not None:
        extras.append(
            " image-sha256='%s'"
            % image_sha256
        )

    return (
        "<metadata><hyperlab:instance "
        "xmlns:hyperlab='%s' schema='1' image='arch' "
        "lifecycle='permanent' device-profile='%s' "
        "network-profile='%s'%s/></metadata>"
        % (
            namespace,
            device,
            network,
            "".join(extras),
        )
    )


def build(domains=None, trust=None, memtotal_kb=7948000, drivers=None,
          networks_active=None, profile_report=True, images=None,
          installed_static=None, installed_managed=None):
    root = Path(tempfile.mkdtemp(prefix="hyperlab-test-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    repo = root / "repo"
    (repo / "group_vars" / "all").mkdir(parents=True)
    (repo / "roles").mkdir()
    (repo / "images").mkdir()
    store = root / "store"
    store.mkdir()
    for name, text in GROUP_VARS.items():
        (repo / "group_vars" / "all" / name).write_text(text.replace("HYPERLAB_ROOT", str(store)))
    (repo / "images" / "debian.yml").write_text("---\nvirtual_size_gib: 20\nstatus: not-built\n")
    for name, body in (images or {}).items():
        (repo / "images" / ("%s.yml" % name)).write_text(body)

    report = root / "hardware-profile.yml"
    if profile_report:
        report.write_text("---\nhost_profile: nitro-3060\n")

    meminfo = root / "meminfo"
    meminfo.write_text("MemTotal:       %d kB\nMemFree:  100 kB\n" % memtotal_kb)

    trust_file = root / "trust"
    if trust is not None:
        trust_file.write_text("%s\n" % trust)

    sysfs = root / "pci"
    sysfs.mkdir()
    drivers = drivers if drivers is not None else {"0000:01:00.0": "vfio-pci",
                                                   "0000:01:00.1": "vfio-pci"}
    ids = {"0000:01:00.0": ("0x10de", "0x2520"), "0000:01:00.1": ("0x10de", "0x228e")}
    for address, (vendor, device) in ids.items():
        entry = sysfs / address
        entry.mkdir()
        (entry / "vendor").write_text(vendor + "\n")
        (entry / "device").write_text(device + "\n")
        driver = drivers.get(address)
        if driver:
            target = root / "drivers" / driver
            target.mkdir(parents=True, exist_ok=True)
            (entry / "driver").symlink_to(target)

    # The installed GPU policy the qemu hook reads, never this host's /etc.
    # By default it matches the repository's gpu_domain_profiles, as after an
    # apply. The fixture's owner stands in for root.
    policy_root = root / "gpu-handoff"
    policy_root.mkdir()
    static_file = policy_root / "domains"
    static = {"win11clean-valley": "clean"} if installed_static is None else installed_static
    static_file.write_text("# exact-libvirt-domain handoff-profile\n"
                           + "".join("%s %s\n" % pair for pair in static.items()))
    static_file.chmod(0o644)
    managed_dir = policy_root / "domains.d"
    managed_dir.mkdir()
    managed_dir.chmod(0o755)
    for name, profile in (installed_managed or {}).items():
        entry = managed_dir / ("%s.conf" % name)
        entry.write_text("%s %s\n" % (name, profile))
        entry.chmod(0o644)

    domains = domains if domains is not None else []
    runner = RecordedRunner()
    virsh = ["/usr/bin/virsh", "-c", "qemu:///system", "-q"]
    runner.register(virsh + ["list", "--all", "--name"],
                    "\n".join(domain["name"] for domain in domains) + "\n")
    declared = ["clean", "dirty", "dev", "lab", "services"]
    active = declared if networks_active is None else networks_active
    runner.register(virsh + ["net-list", "--all", "--name"], "\n".join(declared) + "\n")
    runner.register(virsh + ["net-list", "--name"], "\n".join(active) + "\n")
    # What `virsh event` prints under the C locale when the heartbeat passes
    # with no event: rc 1 and the two status lines.
    for heartbeat in ("60", "5"):
        runner.register(virsh + ["event", "--all", "--timeout", heartbeat],
                        (1, HEARTBEAT_TIMEOUT))
    for domain in domains:
        runner.register(virsh + ["domstate", domain["name"]], domain["state"] + "\n")
        runner.register(virsh + ["dumpxml", domain["name"]], DOMAIN_XML.format(
            name=domain["name"], kib=domain["memory_mb"] * 1024,
            net=domain.get("network", "clean"),
            metadata=domain.get("metadata", ""),
            hostdev=HOSTDEV if domain.get("vfio") else ""))
        runner.register(virsh + ["start", domain["name"]], "Domain started\n")
        runner.register(virsh + ["shutdown", domain["name"]], "Domain is being shutdown\n")

    config = Config(repo_root=repo, overrides={
        "hardware_profile_report": str(report),
        "gpu_handoff_state": str(trust_file),
        "gpu_handoff_refusal": str(root / "refused"),
        "proc_meminfo": str(meminfo),
        "sysfs_pci": str(sysfs),
        "gpu_handoff_domains_file": str(static_file),
        "gpu_handoff_managed_dir": str(managed_dir),
    })
    ctx = Context(config, runner)
    ctx.policy_owner_uid = os.getuid()
    return ctx
