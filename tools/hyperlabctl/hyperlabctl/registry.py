"""The action registry: one table, three consumers.

The rofi palette, the sway keybinds and the panel all read this. Nothing else
may hold a second list of what the CLI can do, or the palette starts offering
commands that no longer exist.

``privileged`` and ``destructive`` are data. Targets are resolved centrally to
an argv list; shell surfaces receive only ``shlex.join`` output from that argv,
never a string assembled from a libvirt name.
"""

import re
from pathlib import Path
from string import Formatter

from .errors import ContractError, Unavailable


ACTIONS = [
    {
        "id": "machine.diagnostics",
        "label": "Collect private Machine diagnostics",
        "command": ["hyperlabctl", "diagnostics", "collect", "{domain}", "--json"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "machine.diagnostics-host",
        "label": "Collect private host-only Machine diagnostics",
        "command": ["hyperlabctl", "diagnostics", "collect", "{domain}", "--host-only", "--json"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "status.show",
        "label": "Show lab status",
        "command": ["hyperlabctl", "status"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "vm.list",
        "label": "List domains",
        "command": ["hyperlabctl", "vm", "list"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "vm.start",
        "label": "Start an unmanaged domain",
        "command": ["hyperlabctl", "vm", "start", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.stop",
        "label": "Shut down an unmanaged domain",
        "command": ["hyperlabctl", "vm", "stop", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.inspect",
        "label": "Inspect a domain",
        "command": ["hyperlabctl", "vm", "inspect", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "domain.manager",
        "label": "Open the domain manager",
        "command": ["hyperlabctl", "open", "manager"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "vm.console",
        "label": "Open the graphical console",
        "command": ["hyperlabctl", "open", "console", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.ssh",
        "label": "Open an SSH terminal for a running managed guest",
        "command": ["hyperlabctl", "open", "ssh", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.clipboard-send",
        "label": "Send the host clipboard text to a running managed guest",
        "command": ["hyperlabctl", "clipboard", "send", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.looking-glass",
        "label": "Open Looking Glass for one running VFIO guest",
        "command": ["hyperlabctl", "open", "looking-glass", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.looking-glass-health",
        "label": "Check a Linux guest's Looking Glass stream, agent and sender",
        "command": ["hyperlabctl", "looking-glass", "health", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.looking-glass-restart",
        "label": "Restart a Linux guest's Looking Glass capture, not the guest",
        "command": ["hyperlabctl", "looking-glass", "restart-capture", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "vm.guest-fullscreen",
        "label": "Toggle true fullscreen inside one running managed guest",
        "command": ["hyperlabctl", "vm", "guest-fullscreen", "{domain}"],
        "privileged": False,
        "destructive": False,
        "target": "domain",
        "requires": None,
    },
    {
        "id": "panel.open",
        "label": "Open the cockpit panel",
        "command": ["hyperlabctl", "panel"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "doctor.run",
        "label": "Explain every problem",
        "command": ["hyperlabctl", "doctor"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "logs.show",
        "label": "Show the libvirt journal",
        "command": ["hyperlabctl", "logs"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "net.list",
        "label": "List the security domains",
        "command": ["hyperlabctl", "net", "list"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "image.list",
        "label": "List the image manifests",
        "command": ["hyperlabctl", "image", "list"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "trust.show",
        "label": "Explain the trust ladder",
        "command": ["hyperlabctl", "trust"],
        "privileged": False,
        "destructive": False,
        "target": None,
        "requires": None,
    },
    {
        "id": "vm.create",
        "label": "Create a domain from its spec",
        "command": ["ansible-playbook", "playbooks/vm-create.yml", "-K",
                    "-e", "guest_spec={spec}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-create.yml",
    },
    {
        "id": "machine.verify-existing",
        "label": "Verify provisioning",
        # When every check passes, the earlier steps are recorded as set up
        # by hand, never as a provisioning run (ADR 0073).
        "command": ["/usr/local/bin/hyperlabctl", "machine", "verify-existing", "{domain}",
                    "--asserted-earlier-steps"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-validate.yml",
    },
    {
        "id": "machine.close-access",
        "label": "Close a Machine's provisioning access",
        # The provisioner's close-access step alone, after a verification
        # found the access open; the CLI refuses it otherwise (ADR 0073).
        "command": ["/usr/local/bin/hyperlabctl", "machine", "close-access", "{domain}"],
        "privileged": True,
        "destructive": True,
        "target": "spec",
        "requires": "playbooks/guest-close-access.yml",
    },
    {
        "id": "machine.provision",
        "label": "Provision a created and projected Machine",
        # The provisioner takes the Machine alone and derives its projection
        # itself; the operation runner accepts exactly this argv (ADR 0017).
        "command": ["/usr/local/bin/privatestack-machine-provision", "{domain}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-create.yml",
    },
    {
        "id": "vm.destroy",
        "label": "Destroy a domain",
        "command": ["ansible-playbook", "playbooks/vm-destroy.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_confirm_destroy={domain}"],
        "privileged": True,
        "destructive": True,
        "target": "spec",
        "requires": "playbooks/vm-destroy.yml",
    },
    {
        "id": "vm.validate",
        "label": "Validate a managed domain",
        "command": ["ansible-playbook", "playbooks/vm-validate.yml", "-K",
                    "-e", "guest_spec={spec}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-validate.yml",
    },
    {
        "id": "vm.managed-start",
        "label": "Start a managed domain",
        "command": ["ansible-playbook", "playbooks/vm-start.yml", "-K",
                    "-e", "guest_spec={spec}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-start.yml",
    },
    # A Machine whose specification leases the GPU is started with it or
    # without it (ADR 0019). The choice is the action's own, never a target:
    # a surface asks for one of these ids and cannot pass another value. The
    # playbook refuses either on a Machine without the lease.
    {
        "id": "vm.managed-start-gpu",
        "label": "Start a GPU-capable Machine with the GPU",
        "command": ["ansible-playbook", "playbooks/vm-start.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_start_gpu=with"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-start.yml",
    },
    {
        "id": "vm.managed-start-no-gpu",
        "label": "Start a GPU-capable Machine without the GPU",
        "command": ["ansible-playbook", "playbooks/vm-start.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_start_gpu=without"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-start.yml",
    },
    {
        "id": "vm.managed-shutdown",
        "label": "Shut down a managed domain",
        "command": ["ansible-playbook", "playbooks/vm-shutdown.yml", "-K",
                    "-e", "guest_spec={spec}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-shutdown.yml",
    },
    {
        "id": "vm.managed-reboot",
        "label": "Reboot a managed domain without replacing QEMU",
        "command": ["ansible-playbook", "playbooks/vm-reboot.yml", "-K",
                    "-e", "guest_spec={spec}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-reboot.yml",
    },
    {
        "id": "vm.resize",
        "label": "Expand a managed domain disk",
        "command": ["ansible-playbook", "playbooks/vm-resize-disk.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_confirm_resize={domain}"],
        "privileged": True,
        "destructive": True,
        "target": "spec",
        "requires": "playbooks/vm-resize-disk.yml",
    },
    {
        "id": "vm.reconfigure",
        "label": "Reconfigure a managed domain offline",
        "command": ["ansible-playbook", "playbooks/vm-reconfigure.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_confirm_reconfigure={domain}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/vm-reconfigure.yml",
    },
    {
        "id": "vm.inventory",
        "label": "Publish managed guest inventory",
        "command": ["hyperlabctl", "vm", "inventory", "{spec}"],
        "privileged": False,
        "destructive": False,
        "target": "spec",
        "requires": None,
    },
    {
        "id": "vm.force-stop",
        "label": "Force-stop a managed domain",
        "command": ["ansible-playbook", "playbooks/vm-stop.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_confirm_stop={domain}"],
        "privileged": True,
        "destructive": True,
        "target": "spec",
        "requires": "playbooks/vm-stop.yml",
    },
    {
        "id": "vm.power-cycle",
        "label": "Power-cycle a managed domain through a full QEMU stop",
        "command": ["ansible-playbook", "playbooks/vm-power-cycle.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_confirm_power_cycle={domain}"],
        "privileged": True,
        "destructive": True,
        "target": "spec",
        "requires": "playbooks/vm-power-cycle.yml",
    },
    {
        "id": "vm.reset",
        "label": "Reset a disposable domain",
        "command": ["ansible-playbook", "playbooks/vm-reset.yml", "-K",
                    "-e", "guest_spec={spec}",
                    "-e", "guest_confirm_reset={domain}"],
        "privileged": True,
        "destructive": True,
        "target": "spec",
        "requires": "playbooks/vm-reset.yml",
    },
    {
        "id": "image.import",
        "label": "Prepare or validate an image from its manifest",
        "command": ["ansible-playbook", "playbooks/image-prepare.yml", "-K",
                    "-e", "image_factory_manifest={manifest}"],
        "privileged": True,
        "destructive": False,
        "target": "manifest",
        "requires": "playbooks/image-prepare.yml",
    },
    {
        "id": "image.validate",
        "label": "Validate a sealed image",
        "command": ["ansible-playbook", "playbooks/image-validate.yml", "-K",
                    "-e", "image_factory_manifest={manifest}"],
        "privileged": True,
        "destructive": False,
        "target": "manifest",
        "requires": "playbooks/image-validate.yml",
    },
    {
        "id": "workbench.seal",
        "label": "Capture, generalize and stage a Workbench candidate",
        "command": ["ansible-playbook", "playbooks/workbench-seal.yml", "-K",
                    "-e", "workbench_domain={domain}"],
        "privileged": True,
        "destructive": False,
        "target": "spec",
        "requires": "playbooks/workbench-seal.yml",
    },
    {
        "id": "usb.allow",
        "label": "Allow one blocked USB device, once or always",
        "command": ["ansible-playbook", "playbooks/host-usb-allow.yml", "-K",
                    "-e", "host_usb_allow_port={usb_port}",
                    "-e", "host_usb_allow_scope={usb_scope}",
                    "-e", "host_usb_allow_device={usb_device}"],
        "privileged": True,
        "destructive": False,
        "target": "usb",
        "requires": "playbooks/host-usb-allow.yml",
    },
    {
        "id": "store.layout",
        "label": "Lay out and verify the image store",
        "command": ["ansible-playbook", "playbooks/image-store.yml", "-K"],
        "privileged": True,
        "destructive": False,
        "target": None,
        "requires": "playbooks/image-store.yml",
    },
]

_IDS = [action["id"] for action in ACTIONS]
if len(_IDS) != len(set(_IDS)):
    raise RuntimeError("duplicate action id in the registry")


def available(action, repo_root):
    """An action with no prerequisite is always available."""
    if not action.get("requires"):
        return True
    if repo_root is None:
        return False
    return (Path(repo_root) / action["requires"]).is_file()


def actions(include_privileged=True, repo_root=None, include_unavailable=False):
    listed = []
    for action in ACTIONS:
        if not include_privileged and action["privileged"]:
            continue
        entry = dict(action)
        entry["available"] = available(action, repo_root)
        if entry["available"] or include_unavailable:
            listed.append(entry)
    return listed


def by_id(action_id):
    for action in ACTIONS:
        if action["id"] == action_id:
            return dict(action)
    return None


def target_choices(kind, repo_root):
    """Return checked-in targets plus host-local generated VM specs."""
    layout = {"spec": ("vm-specs", "*.yml"), "manifest": ("images", "*.yml")}
    if kind not in layout:
        raise ContractError("unsupported action target %r" % kind)
    if repo_root is None:
        raise Unavailable("no repository checkout found")
    root = Path(repo_root).resolve()
    subdir, pattern = layout[kind]
    declared = root / subdir
    if declared.is_symlink():
        raise ContractError("%s must not be a symlink" % declared)
    directory = declared.resolve()
    try:
        directory.relative_to(root)
    except ValueError as exc:
        raise ContractError("%s escaped the repository" % declared) from exc
    if not directory.is_dir():
        raise Unavailable("%s is missing under %s" % (subdir, root))
    candidates = list(directory.glob(pattern))
    if kind == "spec":
        generated = directory / ".generated"
        if generated.exists():
            if generated.is_symlink() or not generated.is_dir():
                raise ContractError("vm-specs/.generated must be a real directory")
            candidates.extend(generated.glob(pattern))

    choices = []
    for item in sorted(candidates):
        if item.is_symlink() or not item.is_file():
            continue
        resolved = item.resolve()
        try:
            resolved.relative_to(directory)
        except ValueError:
            continue
        choices.append(resolved.relative_to(root).as_posix())
    return choices


def _safe_scalar(value, label):
    if not isinstance(value, str) or not value:
        raise ContractError("%s is required" % label)
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ContractError("%s contains control characters" % label)
    return value


def _repo_target(value, kind, repo_root):
    value = _safe_scalar(value, kind)
    choices = target_choices(kind, repo_root)
    if value not in choices:
        raise ContractError("%s is not a checked-in or generated %s target" % (value, kind))
    return value


# A USB device is named by its kernel port path (bus-port[.port...]), the
# same name /sys/bus/usb/devices and USBGuard's via-port use (ADR 0038).
USB_PORT_RE = re.compile(r"^[0-9]+-[0-9]+(\.[0-9]+)*$")
USB_SCOPES = ("once", "permanent")
# The device the operator saw at that port, as vendor:product. The allow is
# bound to it, so a different device plugged into the same port is refused.
USB_DEVICE_RE = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{4}$")


def _usb_port(value):
    value = _safe_scalar(value, "usb port")
    if len(value) > 32 or not USB_PORT_RE.fullmatch(value):
        raise ContractError("%s is not a USB port path" % value)
    return value


def _usb_scope(value):
    value = _safe_scalar(value, "usb scope")
    if value not in USB_SCOPES:
        raise ContractError("usb scope must be one of %s" % ", ".join(USB_SCOPES))
    return value


def _usb_device(value):
    value = _safe_scalar(value, "usb device")
    if not USB_DEVICE_RE.fullmatch(value):
        raise ContractError("%s is not a vendor:product USB id" % value)
    return value


def resolve(action_id, repo_root=None, domain=None, spec=None, manifest=None,
            usb_port=None, usb_scope=None, usb_device=None):
    """Resolve one action to an argv list, rejecting missing or unsafe targets."""
    action = by_id(action_id)
    if action is None:
        raise ContractError("unknown action %s" % action_id)
    if not available(action, repo_root):
        raise Unavailable("%s requires %s" % (action_id, action["requires"]))

    values = {}
    fields = {field for token in action["command"]
              for _, field, _, _ in Formatter().parse(token) if field}
    if "spec" in fields:
        values["spec"] = _repo_target(spec, "spec", repo_root)
    if "manifest" in fields:
        values["manifest"] = _repo_target(manifest, "manifest", repo_root)
    if "usb_port" in fields:
        values["usb_port"] = _usb_port(usb_port)
    if "usb_scope" in fields:
        values["usb_scope"] = _usb_scope(usb_scope)
    if "usb_device" in fields:
        values["usb_device"] = _usb_device(usb_device)
    if "domain" in fields:
        if domain is None and spec is not None:
            domain = Path(values["spec"]).stem
        values["domain"] = _safe_scalar(domain, "domain")
        if action_id in ("machine.diagnostics", "machine.diagnostics-host") and not re.fullmatch(
                r"[a-z0-9][a-z0-9-]{1,30}", values["domain"]):
            raise ContractError("invalid Machine name for diagnostics")

    try:
        return [token.format_map(values) for token in action["command"]]
    except KeyError as exc:
        raise ContractError("action %s has an unresolved target %s" % (action_id, exc)) from exc
