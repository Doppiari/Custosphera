"""Parsing libvirt XML with the standard library.

virsh is the interface (ADR 0004), but its human output is not. Everything read
here comes from dumpxml or a --name listing: the two surfaces libvirt keeps
stable.
"""

import xml.etree.ElementTree as ET

from .errors import Unavailable

HL = "https://github.com/importriri/hyperlab-ansible/hyperlab/1"
HL_LEGACY = "https://github.com/importriri/privatestack-ansible/hyperlab/1"
HL_NAMESPACES = (HL, HL_LEGACY)
QEMU = "http://libvirt.org/schemas/domain/qemu/1.0"


def _pci_devices(root):
    """A PCI hostdev or a hostdev interface anywhere in the document: a
    device the domain demonstrably holds while it runs."""
    return any(
        node.tag == "hostdev" and node.get("type") == "pci"
        or node.tag == "interface" and node.get("type") == "hostdev"
        for node in root.iter()
    )


def _qemu_extension(root):
    """Any element in the QEMU namespace, by URI. The prepare preflight
    refuses it outside policy; what it adds to a running domain is unknown."""
    return any(node.tag.startswith("{%s}" % QEMU) for node in root.iter())


def require_identity(xml_text, name):
    """Refuse a document that is not this one domain's definition.

    A `domain` root with exactly one direct `<name>` equal to the domain
    asked for; anything else could clear one domain with another's devices.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise Unavailable("domain XML did not parse: %s" % exc) from exc
    names = root.findall("./name")
    if root.tag != "domain" or len(names) != 1 or names[0].text != name:
        raise Unavailable("dumpxml for %s did not describe that one domain" % name)


def _pci_address(node):
    if node is None:
        return None
    def part(name, width):
        raw = node.get(name)
        if raw is None:
            return None
        return format(int(raw, 16), "0%dx" % width)
    fields = [part("domain", 4), part("bus", 2), part("slot", 2), part("function", 1)]
    if any(field is None for field in fields):
        return None
    return "%s:%s:%s.%s" % tuple(fields)


def _managed_metadata(root):
    matches = [
        node
        for namespace in HL_NAMESPACES
        for node in root.findall("./metadata/{%s}instance" % namespace)
    ]
    if len(matches) > 1:
        raise Unavailable("domain XML contains multiple supported HyperLab metadata instances")
    return matches[0] if matches else None


GPU_LEASES = ("with", "without")


def _gpu_lease(metadata):
    """Which of its two reviewed shapes a leased Machine is defined in
    (ADR 0019): exactly one of the two words, or nothing was said."""
    if metadata is None:
        return None
    lease = metadata.get("gpu-lease")
    return lease if lease in GPU_LEASES else None


def parse_domain(xml_text):
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise Unavailable("domain XML did not parse: %s" % exc) from exc

    memory_kib = None
    for tag in ("currentMemory", "memory"):
        node = root.find(tag)
        if node is not None and node.text:
            unit = (node.get("unit") or "KiB").lower()
            value = int(node.text)
            memory_kib = value if unit in ("kib", "k") else value * 1024
            break

    sources = []
    for interface in root.findall("./devices/interface"):
        source = interface.find("source")
        if source is None:
            continue
        if source.get("network"):
            sources.append(("network", source.get("network")))
        elif source.get("bridge"):
            sources.append(("bridge", source.get("bridge")))

    hostdevs = []
    for hostdev in root.findall("./devices/hostdev"):
        if hostdev.get("type") != "pci":
            continue
        address = _pci_address(hostdev.find("./source/address"))
        if address:
            hostdevs.append(address)

    vcpus = None
    vcpu_node = root.find("vcpu")
    if vcpu_node is not None and vcpu_node.text:
        try:
            vcpus = int(vcpu_node.text)
        except ValueError:
            vcpus = None

    name_node = root.find("name")
    metadata = _managed_metadata(root)
    return {
        "name": name_node.text if name_node is not None else None,
        "memory_mb": None if memory_kib is None else memory_kib // 1024,
        "vcpus": vcpus,
        "networks": [name for _, name in sources],
        "interface_sources": sources,
        "hostdevs": hostdevs,
        "vfio": bool(hostdevs),
        "pci_devices": _pci_devices(root),
        "qemu_extension": _qemu_extension(root),
        "managed": metadata is not None,
        "product_managed": (
            None
            if metadata is None
            else metadata.get("product-machine") == "true"
        ),
        "image": None if metadata is None else metadata.get("image"),
        "image_sha256": (
            None
            if metadata is None
            else metadata.get("image-sha256")
        ),
        "device_profile": None if metadata is None else metadata.get("device-profile"),
        "lifecycle": None if metadata is None else metadata.get("lifecycle"),
        "network_profile": None if metadata is None else metadata.get("network-profile"),
        "gpu_handoff_profile": (
            None
            if metadata is None
            else metadata.get("gpu-handoff-profile") or None
        ),
        "gpu_lease": _gpu_lease(metadata),
    }
