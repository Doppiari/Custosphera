# Allowed network flows

The frozen flow matrix between HyperLab's five network domains, the host
and the internet. `roles/lab_isolation` enforces it in the `inet
lab_isolation` table, `roles/network_domains` gives each domain its libvirt
network, and `tests/network_flow_matrix_contract.py` checks the rendered
ruleset against this page.

## Between guests and out

| From \ To | clean | dev | dirty | lab | services | hl-lab-testbed | internet |
|---|---|---|---|---|---|---|---|
| clean | no (gateway only) | no | no | no | no | no | yes, NAT |
| dev | no | no (gateway only) | no | no | no | no | yes, NAT |
| dirty | no | no | no (gateway only) | no | no | no | yes, NAT |
| lab | no | no | no | no (gateway only) | no | no | **no** |
| services | no | no | no | no | no (gateway only) | no | yes, NAT |
| hl-lab-testbed | no | no | no | no | no | same network | yes, NAT |

`hl-lab-testbed` is not a product network: it is the nested lab host's own
network ([ADR 0046](adr/0046-nested-lab-host.md)). No Template offers it and
it has no GPU class; it reaches the internet for packages and no other guest
network. Unlike the four product NAT networks, it is not kept off the home
network ([below](#guests-to-the-home-network)).

Traffic between two domains is dropped in both directions, one rule per
ordered pair. `lab` has no libvirt forward at all and, at the host, nothing
enters or leaves its bridge through the forward hook: it is offline because
the host says so, whatever the guest is configured to do. A reviewed service
exposure forwards one LAN port to one service Machine
([`service-vm-contract.md`](service-vm-contract.md)).

## Guests to the home network

For the four product NAT networks (`clean`, `dirty`, `dev` and `services`),
"yes, NAT" above means the internet, not the network the host itself is
connected to. From them the host drops every new connection to these addresses,
so the home router, phones and printers are not reachable at their private
addresses:

| Dropped | IPv4 | IPv6 |
|---|---|---|
| private | `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` | `fc00::/7` |
| shared (carrier NAT) | `100.64.0.0/10` | none |
| link-local | `169.254.0.0/16` | `fe80::/10` |
| multicast and broadcast | `224.0.0.0/4`, `255.255.255.255` | `ff00::/8` |

Machines have no IPv6 route today; the IPv6 ranges are a second line. Replies
still pass, so a service published to the home network
([`service-vm-contract.md`](service-vm-contract.md)) answers. A Machine's own
gateway is the host, so its DHCP and DNS follow
[Guests to the host](#guests-to-the-host).

Two kinds of bridge are not covered and still reach the home network:

- `hl-lab-testbed`, the nested lab host's network;
- a `virbr*` bridge outside the declared networks, such as libvirt's own
  `default` network.

`tests/lab_isolation_home_network_contract.py` checks the rendered rules. On
the host, this shows them with a counter for each drop:

```bash
sudo nft list chain inet lab_isolation home_network
```

## Inside one network

Each of the five networks isolates its guest ports: libvirt's port isolation,
which sets the isolated flag of the kernel bridge on every guest's port. A
Machine therefore reaches its gateway and never another Machine of its
network. The `inet lab_isolation` table cannot do this, because it filters what
the host routes and not what a bridge passes between two of its ports.

What still works:

- DHCP and DNS from the network's own gateway;
- the internet, where the network has it;
- the SSH connection the host opens to a Machine.

What it does not cover:

- a Machine that takes a neighbour's MAC or IP address still receives what the
  host sends to that neighbour;
- a domain the platform did not make can turn its own port isolation off, or
  attach to the bridge directly (`type='bridge'`).

`hl-lab-testbed` does not isolate its port. It holds one Machine, the nested
lab host.

A host whose networks were defined before this needs one restart of the five
networks. Until then an apply writes the new definitions and refuses, because
the active networks differ from them. A check mode run before that apply does
not refuse: it reports that the definition files would change, but it compares
the networks with the files the last apply left, so it does not say that a
restart is needed. After the refused apply, check mode refuses too.

To turn it on, stop the Machines on the five networks, run this once, and start
them again:

```bash
ansible-playbook -K playbooks/network-domains.yml -e network_domains_restart_changed=true
```

## Guests to the host

Default deny. From each guest bridge the host accepts only:

- DHCP (UDP 68 → 67) on that bridge;
- DNS (UDP and TCP 53) to that bridge's own gateway, so no network can query
  another network's resolver;
- replies to connections the host opened, such as SSH and provisioning.

Everything else a guest sends to the host is dropped, IPv4 and IPv6 alike:
host services listening on every address (LLMNR, mDNS and the like) are
not reachable from any guest.

The host itself reaches guests as it decides (SSH over the pinned channel, the
guest agent over its virtio port).

### What fail closed covers

Two things, and no more:

1. **A bridge nobody declared.** While the table is loaded, a `virbr*` bridge
   that is not one of the declared networks reaches nothing on the host, not
   even DHCP, and no packet is routed from any guest bridge to another
   ([`../problems/guest-isolation-skipped-unknown-bridges.md`](../problems/guest-isolation-skipped-unknown-bridges.md)).
2. **A table that is not there when a Machine starts.** The chains accept by
   policy and drop what this page forbids, so without the table every guest
   reaches the host. Before each start, a libvirt hook
   (`/etc/libvirt/hooks/qemu.d/10-hyperlab-lab-isolation`) asks the kernel for
   `inet lab_isolation` and its three base chains, `forward`, `input` and
   `home_network`. If one is missing, listed twice or not attached to its hook,
   if the table is dormant, or if `nft` fails or does not answer, the start is
   refused with one line that says why
   ([`../problems/guests-started-without-the-isolation-table.md`](../problems/guests-started-without-the-isolation-table.md)).

The start check takes effect once libvirt has loaded the hook. If a domain
starts during installation and prevents the restart, or the restart fails,
stop all domains and apply the configuration again before starting another
Machine. The next apply in the same boot retries the pending restart even
if the hook file is unchanged.

To load the table again, run `sudo nft -f /etc/nftables.conf`. It replaces only
this table and leaves the rules libvirt keeps for NAT.

What it does not cover:

- a Machine that already runs when the table goes away keeps running, and
  nothing filters it until the table is back;
- the hook asks for the table and its chains. It does not read the rules in
  them, so a chain emptied by hand passes;
- the VMs of a user session (`qemu:///session`): their libvirt runs without
  privilege and cannot ask the kernel. They are not Machines and the platform
  gives them none of these networks;
- libvirt runs every hook even after one refuses, and the GPU hook comes
  first. A start refused here can therefore still have lowered the GPU's
  class until the next reboot, as a start that went through would have.

## The host to the internet

`lab_isolation` adds no restriction to what the host itself sends. One flow is
opened by the platform without anybody asking for it each time:

| From | To | Port | Why |
|---|---|---|---|
| the host's `systemd-timesyncd` | the time servers of the host's network, or the distribution's pool | UDP 123 | the host's clock |

`roles/base` enables it unless the host profile says `time_client: other`
(`group_vars/all/hardware.yml`). It is a client only: nothing on the host
listens for time requests, no rule of `lab_isolation` changes, and a guest
cannot ask the host for the time. Each guest's own client goes out through
that guest's network, so a Machine on `lab` sets its clock from nowhere. The
platform configures no server: a server that the host's DHCP lease names is
used where `systemd-networkd` runs that connection (the wired one), and the
distribution's pool otherwise. The answers are not authenticated, so whoever
controls the host's network can move its clock
([`../problems/host-clock-was-never-set.md`](../problems/host-clock-was-never-set.md)).

## Not yet

- Per-network VPN egress with a kill switch is not built.
