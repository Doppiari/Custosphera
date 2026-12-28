# ADR 0082 - A laboratory host reached from the operator's first host

Status: Proposed

## Context

The operator has two laptops. The Nitro is the daily host: the platform is
written, applied and published there. A Predator Helios 300 sits idle; its
profile, `predator-3070`, is in `group_vars/all/hardware.yml` with its
evidence fields still null. The operator wants the Predator to become a
second laboratory of the Nitro, so that checks on real hardware and, later,
a second nested gate run there, and each computer knows what is on the
other. Asked how the two talk, the operator decided:

1. **One brain** (2026-12-21). The Nitro decides and publishes. The Predator
   tests and reports; it never writes platform code and never pushes it.
2. **SSH only from the Nitro to the Predator** (2026-12-21). Never the other
   way, never from anywhere else.
3. **The two laptops back each other up, encrypted** (2026-12-22), once a
   day by itself on mains power. The Nitro opens the connection in both
   directions.
4. **Only the operator administers the Predator, at its own keyboard**
   (2026-12-22). A new platform version waits there for the operator's
   password. The automatic checks run inside a virtual machine, from an
   account without administrator rights. The reason: whoever controls the
   Nitro must not be able to erase the copies kept on the Predator.
5. **The Predator is also a full host** (2026-12-23). The operator wants to
   create services and move them between the two, and to play on one while
   the other serves. This widens decision 1: the laboratory stays, closed
   in its own virtual machine, beside Machines and services that hold the
   operator's data. The Nitro is still the only one that writes, decides
   and publishes the platform.

What the tree says today:

- No SSH server of a host listens on a network, and no role enables one.
  Because `openssh` is installed, systemd binds a local socket,
  `/run/ssh-unix-local/socket`; that is not a network listener.
- [`../threat-model.md`](../threat-model.md) treats the host as the computer
  nothing reaches from outside: every connection of the operator goes from
  the host to a guest.
- The host's only firewall table, `inet lab_isolation`, filters what arrives
  from guest bridges. Its input chain accepts everything else, the uplink
  included: a server that listened would answer the whole home network, and
  every other network the laptop joins.
- A Machine on a NAT network leaves its host with the host's own address.
  Seen from a second computer, such a Machine is the first host.
- The nested lab host of [ADR 0046](0046-nested-lab-host.md) is a system
  libvirt domain created by an account in the `libvirt` group, which the
  threat model counts as root, and its QEMU process shares one identity with
  every Machine ([ADR 0037](0037-qemu-process-confinement.md)).

A host that accepts SSH changes the threat model. This record decides it
before any task exists, and builds nothing: after it, nothing listens.

In this record the **first host** is the computer where the platform is
written and published (the Nitro), the **laboratory host** is the one that
is reached (the Predator), the **laboratory** is the account and the virtual
machine on it where published platform code is checked, and the **door** is
the laboratory host's SSH server with its firewall rule and its accounts.

## Decision

Proposed, in nine points. Each says what it rules out.

### 1. Which host may listen

A host listens for SSH only when three things agree: its profile in
`hardware.yml` carries a new key, `laboratory_host: true`; the operator has
opened the door at that host's keyboard (point 6); and the local values of
point 4 are present and well formed. The key is absent from every profile by
default and may only be `true`, as `gpu_passthrough` may only be `false`; any
other value is refused. It is proposed for `predator-3070`. `nitro-3060`
never carries it, and a contract says so by name: the daily host never
listens. The key permits and does not open: another person's Predator that
installs the platform listens for nothing. [ADR 0081](0081-installer-supports-reviewed-laptops-only.md)
already refuses a profile list given on a command line, so the key cannot
arrive that way.

The server is an instance of its own, with one complete configuration that
includes no other file. The distribution's SSH service stays disabled on
every host; a rule that no host answers SSH, which this tree does not have
yet, comes before the door and names this instance as its single exception.

What an operator loses, in one sentence the installer and the documentation
can repeat: *a computer that accepts SSH is no longer one that nothing
reaches from outside; everything on it then depends on the SSH server having
no flaw and on a key kept on another computer.*

Since decision 5 the laboratory host also keeps services and personal
Machines. What separates the laboratory from them:

- **An account of its own**, in no group that gives administration, libvirt
  or devices, with a home on storage that has a size limit, so that a full
  laboratory cannot stop the copies or a Machine.
- **A virtual machine of its own, which is that account's own QEMU
  process**: not a system libvirt domain, on no bridge, with no host device
  and no shared folder, and with user-mode networking. The default udev rule
  gives every account `/dev/kvm`, so this needs no group.
- **No right on the others' disks, networks, copies or definitions.** The
  account cannot read the image store or the store of copies, cannot define
  or join a network, and cannot reach system libvirt or write the Machine
  registry.
- **A filter on what it sends.** With user-mode networking the virtual
  machine's connections leave as the host's own traffic, in the account's
  name. Nothing filters that today: the isolation table has a forward chain
  and an input chain, none for what the host itself sends, and its input
  chain accepts the replies. The laboratory therefore needs a new filter, on
  the host's outgoing traffic, by the account's identity. It allows the
  internet for packages and never the home network, the first host, a guest
  network of that host, declared or not, or the laboratory host's own
  services. One exception, as a Machine has for its own gateway: name
  lookups, port 53 only, to a single resolver address on the laboratory host
  that the filter names. The laboratory itself sends no packet, a lookup
  included, to the home router.

This holds exactly as far as an unprivileged Linux account holds. A flaw in
the host kernel that such an account can use defeats it, and after it the
copies and the personal Machines; the virtual machine puts one more wall
before that flaw, because the code under test runs inside it. It is stricter
than the nested lab on the first host today.

If the laboratory cannot be built this way, because its virtual machine
turns out to need system libvirt, a bridge or the `libvirt` group, then the
separation cannot be held, and the laboratory is the use that goes. The
copies are what only a second computer gives, and the reason for decision 4;
a second place for checks is what the nested lab on the first host already
gives. The Predator then stays a full host that keeps copies and services,
and learns what to check through point 9.

*Why:* a key in the reviewed profile list cannot be set by a local value
or a command line, so the daily host is not one mistake away from
listening. *Rules out:* a switch in local variables that any host could
set; a second profile for the same laptop, which `host_profile: auto` could
not tell from the first and refuses as ambiguous; a laboratory under system
libvirt, as `hl-lab-host` is on the first host.

### 2. Who may connect

One key pair, made on the first host for the laboratory and for nothing
else. Its private half stays in the operator's account there, in a file
only that account reads; it is not loaded into an agent, not copied to a
Machine, to the laboratory host or to the notes repository, and it is left
out of the copies: after a restore the pair is made again and compared
again (point 7). It is never the operator's guest key, never the key that
provisions Machines and never the nested lab's key.

The server accepts public key authentication only: no password, no
keyboard-interactive, no root login, and only the accounts it names. It
gives no agent forwarding, no port, socket or X11 forwarding, no tunnel
device, no terminal, no file transfer subsystem, and takes no environment
and no user start-up file from the session. The accepted public keys are in
root-owned files outside the accounts' homes; every line carries `restrict`,
a forced command and the first host's address. An account cannot add a key
for itself.

Checks and applies are started on the first host without the operator
watching, so the key has no secret that code running as the operator there
does not also hold. Point 3 is what limits a stolen key.

*Why:* a key made for one purpose is revoked without touching anything
else, and its theft opens one account with a fixed list of verbs.
*Rules out:* the guest key, which would make the key of every Machine the
key of a second host; a password; certificates signed by an authority of
the operator's, a third secret worth more than the keys it signs, for two
computers; a key that needs a touch on a hardware token, which ends
unattended use, the only thing the door adds to point 9.

### 3. What the connection may do

A forced command, not a shell. Every accepted key is bound to one
dispatcher. It reads the requested command as text, never through a shell,
and accepts exactly one verb from a list and at most one argument whose form
the list fixes. Anything else, an empty request for a shell included, is
refused with a journal line.

The laboratory's verbs:

| Verb | What it does | Argument |
|---|---|---|
| `state` | reports the platform version the host runs and the one waiting for the operator, the laboratory's commit, its virtual machine, the last result, free space and the door | none |
| `update` | brings the laboratory's own checkout to a commit that is on the published main branch, fetched without credentials from the public repository | a full commit ID |
| `check` | runs the repository's checks at that commit inside the laboratory's virtual machine and returns the result | none |
| `gate` | runs the nested gate; not in the first list (point 7) | none |

`update` never touches the checkout the host itself is applied from: that
one is the operator's, updated at that keyboard. Code never travels through
the door, published or not. A verb runs in the foreground of its
connection, one at a time; nothing it starts outlives the connection except
the virtual machine's disk and the recorded result. What comes back is
text of bounded length, and the first host treats it as a report from
another computer: recorded and shown, never run, never used as a path or a
command.

The list is one data file in the repository, installed root-owned on the
laboratory host by the operator's apply at that keyboard, so the first host
cannot change what is installed. A new verb or a wider argument is an
amendment of this record. Contracts drive the real dispatcher behind the
real OpenSSH server on a pipe, with no listening socket, as
`tests/guest_inventory_contract.py` already does for a guest: every verb
answers, and an unknown verb, a second argument, an argument of the wrong
form, shell characters, a line break, an empty request, a terminal, each
kind of forwarding and the file transfer subsystem are each refused.
Mutations that add a verb, loosen an argument or drop `restrict` must turn
those contracts red, and a check compares the list with the table of the
page that documents it.

*Why:* a session stolen on the first host must not become a shell on a
second computer; a list is read in a minute and tested whole, a shell is
neither. *Rules out:* an unprivileged account with an ordinary shell, which
puts every local flaw of the laboratory host, everything world-readable on
it and its view of the home network one stolen session away; managing the
laboratory host from the first with Ansible and privilege, which gives the
first host root on the second, against decision 4; sending a working tree
through the door, which would run unpublished code there.

### 4. From where

The laboratory host's firewall accepts the door's port only in packets that
arrive on the uplink from one IPv4 address, the first host's, and drops that
port from everything else: another address, IPv6, loopback, every guest
bridge, the laboratory's own virtual machine. The accepted-key lines repeat
the address, so a mistake in one layer is caught by the other. The server
starts only while that rule is in the kernel, as a Machine starts only
while the isolation table is, and stops with it.

The address is not in the repository. Each host names the other in a
root-owned file of its own, outside every checkout, written by the operator
at that keyboard: on the laboratory host the first host's address and the
name of the uplink, on the first host the laboratory host's address. The
value is one literal IPv4 host address. A name, a range, a list, a missing,
unreadable or group-writable file, or a second file that also answers, is
a refusal: the door does not open and the apply says which value is
missing. Keeping the two addresses stable is the operator's, at the router;
when one changes, the door stays shut for it.

An address is not an identity. On the home network any device can take the
first host's address while it is off, and on another network the laptop
joins some device may hold it. Such a device reaches the SSH server before
login, never an account. The laboratory host is therefore a computer that
stays at home: the door is closed before it leaves.

*Why:* the home network holds phones, printers and other people's devices,
and Machines leave their host with its address. *Rules out:* an address in
the public repository, which publishes the home's addressing and would admit
a stranger's address on another installation; a host name, because whoever
answers for the name chooses the address; admitting the home subnet; a
tunnel between the two computers, which is a second listening service and a
second key system to protect the first; a cable between the two, which works
only while it joins them.

### 5. What stays impossible

- **The laboratory host cannot reach the first host.** The first host has
  no listening server and its profile cannot carry the key. The door's
  accounts hold no private key and no credential, and nothing is forwarded
  back to them. The laboratory host answers and never begins: even its own
  copies are fetched by the first host.
- **A Machine on either host cannot use the door.** On the first host a
  Machine has no key, and it is kept off the home network before the door
  opens (point 7), because the address rule alone would admit it. On the
  laboratory host the guest-to-host default deny already drops what a bridge
  sends to the host, the door's rule admits the uplink only, and the
  laboratory's virtual machine connects as its account, not from the uplink.
- **The door carries no secret of the first host.** The server refuses agent
  forwarding and the first host's client does not offer it. Towards the
  laboratory travel a verb and a commit ID, nothing else: no environment, no
  file, no GitHub credential, no guest key.

*Why:* the laboratory host runs code the first host published and keeps
Machines of its own, so nothing on it may hold a way back; decision 2 allows
one direction. *Rules out:* a credential on the laboratory host so that it
can push its results anywhere; a connection the laboratory host opens to say
it has finished. The first host asks.

### 6. How it is seen and stopped

- **Seen.** While a session through the door is open, the laboratory host's
  own bar says so and names the account: laboratory, copies received or
  copies handed out. The bar reads the host's session records, never
  anything the session says, and shows unknown when it cannot read them,
  not closed. With nobody logged in at the laboratory host there is no bar,
  and the journal is the only record.
- **Recorded.** One journal line when a session opens (account, key
  fingerprint, source address), one per verb (verb, argument, result,
  duration), one per refusal (the refused text, cut and made printable) and
  one when it closes.
- **Stopped.** One command at the laboratory host's keyboard, with the
  operator's password, closes the door: it stops the server and keeps it
  stopped across restarts, ends every open session, stops everything the
  door's accounts run, the laboratory's virtual machine included, and
  removes the firewall rule. Opening it again is the same kind of act.
  Applying a platform version never opens a closed door.

*Why:* nothing is adopted implicitly, and the side that may be compromised
is not the one trusted to close. *Rules out:* closing by deleting the key
on the first host; a notification as the only sign, which is missed when
nobody looks; closing by itself after some idle time, which the daily
copies of decision 3 exclude.

### 7. Copies through the same door, kept apart from the laboratory

This record designs no backup; [ADR 0036](0036-machine-snapshots-and-backups.md)
does. Whatever it chooses keeps these six:

1. **Their own keys and two more accounts.** One account receives the first
   host's copies, the other hands out the laboratory host's; each has a key
   pair of its own, made on the first host, and a forced command that is
   one fixed operation of the copy tool. Never the laboratory's key,
   account or verbs. The first host opens both: it sends its copies and
   fetches the other's, encrypted before they leave the host they belong
   to.

   Nothing the first host sends can remove a copy, which is what decision 4
   asks. The receiving account adds and never changes or deletes. The store
   has a limit of its own, in bytes and in copies accepted, on storage that
   a full store cannot take from Machines, services or the laboratory. At
   the limit a new copy is refused and the laboratory host shows a warning;
   nothing is pruned to make room. An old copy is deleted only by the
   operator at that keyboard.

   A retention that runs by itself is allowed only once ADR 0036 proves that
   what arrives cannot drive it: age is counted from arrival by the
   laboratory host's own clock, never from a date the sender supplies;
   nothing goes before a minimum age; nothing goes by count alone. The proof
   is a contract that sends more copies than any count, some dated in the
   future, through the receiving account, and finds every earlier copy still
   there. The count that prunes the oldest in that record's snapshot option
   A is for a host's own snapshots and is not applied to this store.

   What remains: whoever controls the first host can fill the store to its
   limit with worthless copies, so that later good ones are refused while
   the warning shows. The earlier ones stay.
2. **The laboratory has no right on the store.** Its account, and
   everything that account runs, cannot read, change or delete the store of
   copies.
3. **No libvirt group, no root without the operator.** The laboratory
   account is not in `libvirt`, and nothing the first host publishes runs as
   root on the laboratory host without the operator at that keyboard. The
   nested gate uses system libvirt today (ADR 0046), so it cannot run there
   as it does on the first host. The verb `gate` stays out of the list until
   the gate is proved inside the laboratory's own virtual machine, with
   nested virtualization and no system libvirt on the host; if that cannot
   be proved, the gate stays on the first host.
4. **First keys are compared on both screens.** Three public keys go to the
   laboratory host and its host key comes to the first host. None is secret,
   so any carrier will do; the carrier is not trusted. At the laboratory
   host the command that installs the keys shows the SHA-256 fingerprint of
   each and waits; at the first host the laboratory host's key is pinned
   only after the operator has read the same fingerprint on the laboratory
   host's screen. Nothing is trusted on first use.
5. **A reinstallation erases the door and the store.** The installer erases
   the internal disk, and with it the laboratory host's host key, the
   installed public keys, the local address file, the laboratory with its
   checkout and virtual machine, the Machines and services kept there, the
   records of which services it owns, and the first host's copies. The door
   comes back closed. The pin on the first host then refuses the new host key, which is
   correct, until point 4 is repeated; and the first host must report an
   empty or different store as a loss, never start again in silence.
6. **Closing the door ends the open sessions**, a copy in progress
   included; an interrupted copy leaves the store as it was before.

Two things must be true before the door opens; neither is in this tree
yet. No Machine reaches the home network, on both hosts: the four product
NAT networks are refused every private address. And on the first host the
bridges that rule does not cover, the nested lab's `hl-lab-testbed` and any
undeclared one, are refused the laboratory host's address too.

*Why:* the copies are the reason for decision 4, and the laboratory is
where code that nobody has checked yet runs; the two share a door and
nothing else. *Rules out:* one account for checks and copies, where a flaw
in a verb reaches the copies; a receiving account that can delete, which
lets whoever holds the first host erase both; pruning received copies by
count or to make room, which lets whoever sends the most choose what is
erased.

### 8. Services that move, named here and designed later

Three more verbs at most: `receive`, `start` and `stop`. They act only on
services the operator approved once at the laboratory host's keyboard. A
service has one owner at a time, recorded on both hosts; a missing record,
or two records that disagree, is a refusal on both. A service moves while
it is stopped, as a checked copy of its disk, and never with a GPU: the GPU
policy belongs to one host and one boot. Its definition does not travel:
each host renders its own from the reviewed service specification.

`start` and `stop` act on system libvirt, which is root authority. These
verbs therefore cannot belong to the laboratory account. They need a key
and an account of their own and a small privileged step limited to the
approved services, which would be the first thing the first host can start
as root on the laboratory host without the operator there. That widens
decision 4, and a record of its own decides it before any of it is built.
Until then the three verbs do not exist.

*Why:* a stopped service is one checked file and one record, the pattern
the service backups already prove; an owner recorded twice is the only
guard against the same service running on both hosts.
*Rules out:* live migration. It needs the two hypervisors to connect to
each other as root-equivalent peers, in both directions; it sends the
memory of a running service across the home network; it requires the two
processors to present the same features to every service; it cannot carry a
passed-through device; and a link that drops in the middle can leave the
service running on both hosts or on neither.

### 9. The alternative without a listening host

The two computers already share a private notes repository: each writes its
state there and reads the other's. That covers state, tasks and results,
with no listening server on either side. It cannot start a check without
waiting for the operator: someone at the laboratory host has to read the
task and run it. It also carries no copies and moves no service, so
decisions 3 and 5 would need another carrier, such as a disk the operator
moves by hand.

If the operator finds the door not worth what point 1 says it costs, this
alternative stays as it is, and nothing in this record needs to be built.

*Why:* it is what exists, it needs no decision, and it is the measure of
what the door adds: starting a check, a copy or a move without the operator
at the second keyboard. *Rules out:* a timer on the laboratory host that
reads tasks from the notes repository and runs them. It is the same door
with a weaker lock: whoever can write the repository, its hosting account
included, could start work, with no key of point 2 and no address of
point 4.

## Work that would follow, in order

Not written here. Step 7 is the first that can open the door, and
everything points 6 and 7 ask of an open door is in steps 1 to 7.

1. The profile key and its strict reading; nothing uses it yet.
2. No host answers SSH: the distribution's service and the local socket are
   off, with the laboratory instance as the one named exception.
3. Machines kept off the home network on both hosts, and the bridges that
   rule leaves out refused the laboratory host's address on the first.
4. The laboratory account, its storage limit, the filter on what it sends
   with its one name-lookup exception, and its virtual machine without
   system libvirt, with the checks proved inside it. The operator starts it
   at the keyboard.
5. The dispatcher and the list of verbs, with their contracts on a pipe.
6. The visible state in the laboratory host's bar, read from the host's
   session records. With no door it shows none.
7. The door: the server instance, the local values and their refusals, the
   firewall rule bound to the server, the installation of the public keys
   with their fingerprints shown, the commands that open and close it, the
   journal lines. The command that opens it refuses while any of steps 1 to
   6 is missing on that host.
8. The first host's side: the key, the pin after the comparison, a client
   that forwards nothing, the returned text handled as data.
9. The nested gate inside the laboratory's virtual machine, and the verb.
10. Copies: the decision of ADR 0036 first, then the two accounts, the
    store's limit and its warning.
11. Services that move: their own record first.

## Left to the operator

Five answers are needed before this record can be accepted:

1. Whether the door is built (recommended) or point 9 is enough.
2. Whether the connection gets a forced list of verbs (recommended) or a
   shell.
3. Which use goes when the laboratory cannot be kept apart: the laboratory
   (recommended), or the copies and services.
4. Whether the Predator stays at home while the door is open (recommended),
   or travels with it open, which needs more than an address.
5. Whether the public profile `predator-3070` may say that this laptop
   model may be a laboratory (recommended), given that the key opens
   nothing by itself.

Four can wait for their steps:

6. Whether the first host may ever start or stop a service on the
   laboratory host without the operator there (point 8, step 11).
   Recommended: no, until a record of its own decides it.
7. Whether the nested gate runs there only inside the laboratory's own
   virtual machine (recommended) or the laboratory account gets system
   libvirt, against decision 4 (step 9).
8. Whether each laptop gets a fixed address at the home router (step 7).
   Without them the door as proposed cannot open.
9. Whether old copies are deleted only by the operator at that keyboard
   (recommended until proved otherwise) or also by a retention that
   ADR 0036 proves (step 10).

## Consequences and evidence

Once built and opened, the laboratory host is the only host of the platform
that something reaches from outside, and the threat model changes for it
alone: the SSH server before login, the dedicated keys and the dispatcher
join its trusted base. A compromised first host gains the verbs of point 3
and the two copy operations of point 7 there: it can add copies until the
store's limit refuses new ones, and fetch the laboratory host's encrypted
copies. It gains no shell and no root, and while old copies are deleted only
at that keyboard it cannot change or erase one. The daily host is unchanged
and still listens for nothing.

Nothing is built or verified. This record changes documentation only: the
threat model has one row marked proposed, and
[`../hardware-profiles.md`](../hardware-profiles.md) names the role without
adding the key. The hardware checks belong to the steps above, on both
laptops.
