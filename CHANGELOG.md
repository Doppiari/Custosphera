# What's new in Custosphera

Newest first. Every change that a user or contributor would notice is listed
here, in the same commit that makes it, under the day it was finished.

There is no release yet. These changes pass the automated tests; that does not
mean each one has been checked on a laptop. Hardware results are kept
[separately](evidence/hardware/compatibility.yml), and the
[draft notes for version 1](docs/release-notes-v1.md) say what is still missing.

## 2026-12-31

- **Changed:** **New Machine** now lists every Template. The ones that cannot be used yet are
  under **Not available yet**, dimmed, each with what it waits for, instead of being left out.
  The page now opens with the first server without the graphics card already chosen, so only
  its name is missing. This passes the automated tests; it has not been seen on a laptop yet.
- **Fixed:** when the SSH key for Machines cannot be read, **New Machine** says so in a sentence
  that names the key, and no longer shows a system error with the full path of your home folder.
- **Added:** the firewall rule that keeps Machines off the home network is now also tested by
  sending real packets through it, in a throwaway network namespace, where the system allows
  one. Where it does not, the test says that it did not run.
- **Changed:** a Machine on clean, dirty, dev or services reaches the internet but no
  longer the home network: the router, phones, printers and anything else at a private
  address. A service published to the home network still answers. The check before a
  Machine starts now also refuses when the firewall chain that holds these rules is
  missing; it does not read the rules, so a start does not prove that they are there.
  Before you apply the host configuration, stop every virtual machine of the system's
  libvirt, the nested lab included: libvirt must restart once.
- **Added:** a Machine you create from now on as Gaming (clean) or Gaming (dirty) can be
  started with the graphics card or without it, for downloads and settings while another
  Machine has the card; games need the card. It is still created with the card, and the
  gaming Machines you already have keep it at every start. This passes the automated tests;
  it has not been tried on a laptop yet.
- **Added:** a Machine you create from now on as a Development Workstation can be started with
  the graphics card or without it: Machines shows **Start with the GPU** and **Start without
  the GPU**, so a second one can run while the first has the card. It is still created with the
  card, which must be free while it is set up. Without the card its desktop is on the console,
  not in Looking Glass. The Machines you already have keep the card at every start. This passes
  the automated tests; it has not been tried on a laptop yet.
- **Changed:** the desktop shell now calls the networks **Trusted**, **Dev**, **Services**,
  **Risky** and **Offline**. Trusted is the network `clean`, Risky is `dirty` and Offline is
  `lab`: commands and files keep those ids, and searching in the shell finds a network by
  either word. A network of your own whose id reads like one of these names has the word
  `custom` before it, so `trusted` never looks like Trusted. This passes the automated tests;
  it has not been seen on a laptop yet.
- **Changed:** on a screen narrower than 820 pixels the top bar leaves out the GPU icon while
  the word GPU stands beside it, so the warnings that share the bar keep room for their
  words. This passes the automated tests; it has not been seen on a laptop yet.
- **Fixed:** the list of windows now gives up within two seconds also when the program that asks
  the compositor leaves another process holding its answer open. It could wait for as long as
  that process lived. This passes the automated tests; it has not been run on a laptop yet.
- **Changed:** the search (`SUPER + SPACE`) now puts your Machines first and the closest name
  at the top, so typing `dev` and Enter opens the Machine `dev` and no longer USB devices. Each
  Machine's row says its networks and whether it is on or off, and each page says in plain words
  what you find there. Words like `stop`, `shut down`, `wifi`, `sound` and `wallpaper` now lead
  to the page that has them and to nothing else; typing one never runs anything. This passes the
  automated tests and has not been seen on a laptop.

## 2026-12-30

- **Changed:** Machines on the same network can no longer reach each other. Each one still
  reaches its own gateway for DHCP and DNS and the internet where its network has it, and the
  host can still open an SSH connection to it. A host that already has the five networks must
  restart them once, with their Machines stopped, before its next apply goes through; the
  [network flows](docs/network-flows.md#inside-one-network) page has the command. This passes
- **Fixed:** a Machine whose network cable you unplugged in its saved definition keeps it
  unplugged when a start or a reconfiguration rewrites that definition, for example to give
  the Machine less memory. Before, the cable was plugged back in without a word. This passes
  the automated tests; it has not been run on a laptop yet.
- **Added:** under Hyprland the desktop can now list the windows of every workspace: where
  each one stands on its screen, and whether it belongs to this computer, to a Machine and
  its network, or is not verified and why. The list never holds a window's title or
  application name, because a Machine can write anything there. Nothing shows the list yet;
  this passes the automated tests and has not been run on a laptop.
- **Removed:** the Sfere page, which showed the same Machines as the Machines page. Machines is
  now the first page, and a click on the Custosphera mark in the bar opens it. The click closes
  a New Machine form left open, unless its Machine is being created, and keeps a Machine you
  had selected. The old `workspace sfere` shell command no longer exists. The next apply also
  takes the page's files off the computer: like any other change of the shell it is refused
  while a Machine connection is open, and it stops, deleting nothing, when a folder or a link
  has one of their names or a link leads to their folder. The **Ambient motion** switch in the
  System panel stays but has nothing to move, because only that page used it. This passes the
  automated tests and has not been seen on a laptop yet.

## 2026-12-29

- **Added:** you can check what an interrupted Machine creation left in the image store without
  changing anything, even on the first attempt. You can require a free name, and the check
  fails if libvirt cannot confirm whether the name is in use. This passes the automated tests;
  it has not been run on a laptop yet.
- **Changed:** the shell can ask whether its desktop is bare and drawn on the
  integrated graphics; nothing uses it yet.
- **Added:** one command, `privatestack-machine-delete NAME`, run from the checkout, now
  deletes a Machine that is shut off: it destroys the Machine with its disk, asking for the
  host password once, and then removes what still listed it for your user, keeping the output
  of its setup runs. It refuses a Machine that is running, has no domain, no longer matches
  its record or is being set up, and also one whose creation was cut off in its first step
  or whose setup record cannot be read, because the second step would then keep the Machine's
  record after its disk was gone. When a step fails it says what is left, which command to
  run again and when the other one must wait. The command arrives with the next apply of the
  host; this passes the automated tests and has not been run on a laptop yet.
- **Added:** the lock screen of the Hyprland session now shows the name Custosphera under
  the date, above the password field, as in the approved design. The program that locks the
  screen and the settings of its password field are the same as before, and nothing of the
  Sway session's lock was changed. This passes the automated tests; the lock screen has not
  been locked or unlocked on a laptop with this change yet.
- **Changed:** the network label of a fullscreen window now disappears while the launcher,
  the system panel or a confirmation dialog is open on that screen, so it can never cover
  their commands. The coloured ring stays as before. Other screens keep their labels, unless
  the shell cannot tell which screen the dialog is on: then every label goes until it can.
  This passes the automated tests and has not been seen on a laptop.
- **Fixed:** choosing a standard Machine now works even when the template defaults to
  the dedicated GPU. Only a Machine created with the GPU inherits its handoff profile.
- **Fixed:** a template that does not say its default GPU handoff profile is now refused
  with the reason, instead of being read as if it had said none.
- **Fixed:** the Machine catalogue and registry now refuse repeated keys in a template,
  image manifest or Machine record, even when both values agree.
- **Added:** workstation and gaming templates can give new Machines with a dedicated GPU
  the choice to start without it on a Linux image that supports both ways of running.
  No published template offers this yet, and existing Machines keep their settings.
- **Changed:** a Machine that can run with or without the dedicated GPU now says so on the
  GPU line of its card in the Machines view: **Running without the GPU** while it runs
  without it, and **Starts with or without the GPU** while it does not run. Before, it read
  like a Machine that never has the GPU, or like one that always has it. With the GPU it
  still reads **GPU held**. No Machine template offers this choice yet; this passes the
  automated tests and has not been seen on a laptop.
- **Changed:** forgetting a destroyed Machine now keeps the output of its setup runs instead
  of leaving it where the next Machine of the same name would overwrite it or show it as its
  own. `hyperlabctl machine forget` moves it into a `deleted` folder beside it, named with
  the Machine and the date and time, never over something already there, and no longer
  leaves an empty leftover file of the Machine behind. Nothing empties that folder: remove
  from it by hand what is no longer wanted. This passes the automated tests; it has not been
  run on a laptop yet.
- **Changed:** a setup run or a check that was waiting for a Machine while that Machine was
  being forgotten now stops with nothing started, instead of going on for a Machine that is
  no longer there. This passes the automated tests; it has not been run on a laptop yet.
- **Added:** the nested test lab can now have two emulated USB sticks plugged in and pulled
  out while it runs, so handing a USB device to a Machine can be tried without real
  hardware. A stick is never part of the lab as it is saved: when the lab stops, it comes
  back without one. This passes the automated tests; it has not yet been tried in the lab.
- **Fixed:** the check that keeps real hardware out of the nested test lab now refuses a
  lab description it would only read in part: extra arguments handed straight to QEMU, a
  second list of devices or a second name. Any of them could have carried a USB disk or
  a device of the computer past the check.

## 2026-12-28

- **Added:** one command, `sudo custosphera-backup list`, now says for every Machine whether a
  copy of it exists, and names what is not covered at all: the libvirt domains that are not
  Machines of Custosphera, home folders, Machine records and specs, host settings, Secure Boot
  keys, the disk's encryption header, Golden Images and ISO files. Today a Machine has no copy
  unless it runs a registered service that was backed up, and the list says that such a backup
  is on the same disk and not encrypted. The command only reads: it makes no copy. It is
  installed by a playbook of its own, on request. This passes the automated tests; the command
  has not run on a laptop yet.
- **Fixed:** a workstation set up for the dedicated GPU no longer waits a minute and a half
  for the graphics card and then refuses the login when it was started without it. It now
  sees at once that the card is not there and opens the same desktop on the Machine's
  ordinary virtual display; with the card it starts exactly as before. This reaches a
  workstation when its setup is applied again. It passes the automated tests; no
  workstation has been started without its GPU on a laptop yet.
- **Added:** a sealed workstation image can be copied out of the image store into a folder
  you name, for example on a USB stick, to bring it to your own second computer, which
  imports it with the two usual commands. The copy is read back from the stick and compared
  before it gets its name, nothing already on the stick is replaced, and a Windows image, an
  image with personal data in it and an image that can simply be downloaded are refused.
  This passes the automated tests; no image has been carried between two laptops yet.
- **Added:** you can carry a sealed Linux workstation capture to your own
  second computer on a USB stick. The export reads back and verifies the
  copy before giving it a final name and refuses to overwrite existing files,
  even if they appear during the copy.
- **Fixed:** after an interrupted setup, the next run now rebuilds missing or
  outdated boot images before making GPU passthrough the default. If the rebuild
  fails, setup keeps the current boot entry and retries on the next run.
- **Changed:** on the second laptop, the virtual CPUs of a Machine that uses the graphics
  card are now kept on whole CPU cores, the two threads of each core together, with at
  least one core never given to the Machine and the same layout shown inside it. Before,
  they could run on any thread. This only says where the Machine runs: the laptop's own
  programs can still use those cores, and the gaming mode that keeps them away exists on
  the first laptop only. Which threads share a core is taken from that laptop's own
  hardware report, never assumed: without that part of the report the Machine is refused
  and told to run the hardware check again, and so is a number of virtual CPUs other than
  2, 4, 6, 8 or 10 on its six cores. A Machine with the graphics card that was created on
  the second laptop before this change is refused at its next start, because its saved
  record has no such layout; it gets one only by being destroyed and created again, which
  removes its disk. The first laptop keeps its two reviewed layouts unchanged. This passes
  the automated tests; no Machine has started this way on the second laptop yet.
- **Fixed:** importing a Linux image that says it carries the QEMU Guest Agent now installs
  the tool that looks inside the image before it downloads or copies anything. On a host
  that had never sealed an image the tool was missing: the import copied the whole image,
  was refused at its last check and deleted it. If the tool cannot be installed, the import
  now stops before it downloads or copies anything and leaves nothing behind. Checking an
  image that is already there still installs nothing. This passes the automated tests; no
  import has run on such a host yet.
- **Changed:** the ready-made Machines that use the graphics card, the accelerated
  development workstation and the two gaming ones, no longer ask for a fixed 16 GB of
  memory. Creating one gives it what fits the computer at that moment, up to its limit:
  16 GB on an idle laptop with 32 GB, usually 8 or 9 GB on one with 16 GB, where a fixed
  16 GB was always refused. A later start can make it smaller when less memory is free and
  never larger; only a confirmed reconfiguration sizes it again. The two gaming ones were
  refused on every computer and are now accepted. A workstation already created with the
  fixed size is refused at its next start until it is reconfigured once, with the confirmed
  command the playbook guide gives. This passes the automated tests; no laptop has started
  these Machines with the new sizes yet.
- **Added:** a Machine that can run with or without the dedicated GPU now has two start
  buttons in the Machines view, **Start with the GPU** and **Start without the GPU**, in
  place of the single **Start**. The first is greyed out, with the reason beside it, while
  another Machine is using the GPU or when the GPU was already used at a lower trust level
  since the computer was switched on. No Machine template offers this choice yet, so the
  buttons appear only for a Machine whose definition was written by hand; this passes the
  automated tests and has not been tried on a laptop.
- **Added:** the hardware report of a host now says which CPU threads share a core, as its
  own kernel numbers them, so that a CPU plan for a new laptop need not assume the numbering
  of the first one. When the kernel's lists are missing or do not agree with the number of
  threads, the report records that they could not be read, and the setup says why and goes
  on; nothing is guessed. No CPU plan uses the new line yet. This passes the automated tests
  and has not been run on a laptop.
- **Changed:** setting up a host now checks, before it changes the boot menu, that the
  computer's early boot image is built to open the encrypted disk the way the Custosphera
  installer sets it up. A computer encrypted another way is refused with what was found, and
  nothing about how it starts is changed. Before, it was given a default boot entry that
  could not open its disk. This passes the automated tests; it has not been applied to a
  laptop yet.
- **Changed:** the proposed decision on backups now records five answers of the operator and
  chooses an encrypted history kept on the laptop plus a copy on a second laptop, which the
  first can add to and never erase. The state of a stopped Machine would be kept as a cheap
  clone beside it, to undo a mistake. Nothing is built: Machines still have no backup, and one
  question, where the paper copies of the recovery key are kept, is open.
- **Added:** one command removes what is left of a Machine once it has been destroyed:
  `hyperlabctl machine forget NAME --confirm NAME` takes it out of the list of Machines
  and frees its name, where two commands were needed before and a leftover file stayed.
  It refuses while the Machine still exists, while it is being set up or checked, and
  when its creation stopped at the first step, because part of its disk may then be
  left where the command cannot look. This passes the automated tests; it has not been
  run on a laptop yet.
- **Changed:** closing the lid, the suspend and hibernate keys and an idle session now do
  nothing on a Custosphera host. Setting up the host tells the system to ignore them, has it
  read that setting without ending any session, and stops with the name of the setting if
  the system still reports another value. Before, only the first laptop had this, set by
  hand, and on a fresh install each lid close asked for a sleep that was then refused. This
  passes the automated tests; the new setup has not been applied to a laptop yet.
- **Added:** a proposed decision on how a second laptop can become a laboratory that the
  first one reaches over SSH: which computer may listen, the three keys that may connect
  (one for checks, one for each direction of the encrypted copies), the short list of
  commands each accepts instead of a shell, and how the connection is seen and closed.
  Nothing is built and no computer listens for SSH; the decision waits for the operator's
  answers.
- **Fixed:** a source archive of the repository now contains the installer's avatar. Only
  the headless ISO leaves it out.
- **Added:** a computer that never had Custosphera now makes the SSH key it enters its
  Machines with, so the first Machine can be created without preparing a key by hand. A
  key that is already there is never replaced: if only half of one is found, the setup
  goes on and says what to settle.
- **Added:** a Machine that can use the graphics card can now be started with it or
  without it in the same guarded way as every other start: in its own window, with the
  password asked there. One Machine never has two starts under way, whichever of the three
  was asked. Machines does not show the two new starts yet, and no Template offers that
  choice.
- **Changed:** setting up a host now checks the disk layout before it changes the boot
  menu. On a disk that the Custosphera installer did not prepare, the run stops with the
  reason before the boot menu, its entries and the settings of the early boot image are
  touched. What is set up before the check stays in place: the basic system settings, and
  the virtualization packages and services.

## 2026-12-27

- **Changed:** a Machine that can use the graphics card, when it is set up or running
  without it, is now recognised as the same Machine. It keeps its place in Machines, the
  health check verifies its graphics card policy instead of asking to remove it, and its
  diagnostics can be collected. No Template offers that choice yet, so the Machines of
  today read as before.
- **Changed:** in Machines, **Shut down** on a throwaway (disposable) Machine now asks
  first and says that everything in it is deleted, or may be deleted when the host cannot
  tell. A permanent Machine is shut down at once, as before. Every question about a
  Machine also shows its network beside its name.
- **Changed:** on its card and in its details, a Machine whose setup was never checked
  reads "Setup not checked" instead of "Not verified yet", and one checked after a setup
  by hand reads "Setup checked · done by hand".
- **Changed:** **Force stop** is offered for every running Machine Custosphera manages,
  also one without the graphics card, so a Machine that hangs can be stopped from its
  pane. It still asks for the name to be written again.
- **Changed:** when an action on a Machine is not available, the reason is in plain words,
  such as "Start the Machine first" or "This Machine has no fast screen: use the console".
- **Changed:** a disposable Machine now starts with a fresh copy of its firmware settings,
  so nothing a program stored there in one boot is found at the next. After it is shut down
  or stopped, the host checks that its temporary disk is really gone and says so; while one
  is still there, the stop fails and the next start is refused, with what to do. This passes
  the automated tests; no real Machine has been started this way yet.
- **Fixed:** a start asked to give a Machine the GPU could save that form before noticing
  that the host's hardware settings gave two answers about the graphics card. The reviewed
  graphics card and CPU settings are now read strictly before anything is saved, and two
  answers are refused.
- **Fixed:** a start could report success when a running Machine changed between its two
  checks. If the latest GPU setting differs from the one requested, the start now refuses
  and says which one it found.
- **Fixed:** after a kernel update, an apply now builds the Looking Glass memory module for
  the kernel that is running when only a build for another kernel exists. When the running
  kernel's own files are already gone it stops and says "The system was updated and waits
  for a restart. Restart, then apply again." Before, any build of the module counted, and
  the apply failed later, at loading it, without naming the cause. This passes the
  automated tests; no kernel update has gone through it on a laptop yet.
- **Changed:** a Custosphera host no longer goes to sleep. Setting up the host now switches
  off suspend, hibernation and their two combined forms, then asks the system whether it
  would still sleep and stops with the answer if it would. Before, only the first laptop had
  this, set by hand, and a fresh install could suspend. Suspend in the Control Center is
  still shown, and the system refuses it. This passes the automated tests; the new setup has
  not been applied to a laptop yet.

## 2026-12-26

- **Added:** the host now offers virtual machine firmware with Secure Boot on and Microsoft's
  keys in it, which every Windows Machine asks for. Before, no installed firmware had those
  keys, so a Windows Machine could not be created. Linux Machines keep the firmware they
  have. This passes the automated tests; no Windows Machine has started with it yet.
- **Fixed:** the host now loads updated firewall rules even when a running
  Machine prevents installation of the start guard. If libvirt could not
  restart to load the guard, the next apply retries once all Machines stop.
- **Fixed:** in Machines, the answer to **Start**, **Shut down**, **Reboot guest** and
  **Restart capture** is now read at the bottom of the Machine's pane without scrolling,
  and follows the operation until it ends or fails. It stood only at the end of the list,
  out of sight. The whole detail is still there, under Activity.
- **Added:** a Machine whose specification says `gpu_lease: optional` can now be started
  with or without the GPU: add `-e guest_start_gpu=with` or `without` to
  `playbooks/vm-start.yml`. The start without it works while another Machine uses the GPU. A
  running Machine is never changed, and a start that asks for nothing keeps the last form.
  No Template offers this yet, and it has not been tried on a laptop.
- **Fixed:** a hardware report that names the host or its graphics card twice is now
  refused by Create, Reset, Start, Power Cycle and Validate, when they check the host's
  graphics card. Before, the last of the two answers was used without a word.
- **Fixed:** the laptop's volume, mute and brightness keys now change the host's sound and
  screen also while a Machine's window has the keyboard. Before, they went to the Machine
  and nothing happened. A Linux Machine still gets its own volume with Alt and the volume
  keys.
- **Fixed:** after a power loss, the temporary disk of a disposable Machine that was
  running is removed at the next boot of the host, before any Machine starts. Before, what
  that Machine wrote stayed on disk until the same Machine was started again. This passes
  the automated tests; it has not been tried with a real power loss yet.
- **Fixed:** the threat model and the draft notes for version 1 no longer say that a
  disposable Machine keeps an open guest agent and an old SSH key after a restart. Managed
  Start and Power Cycle already close the agent again and record the new key; this passes
  the automated tests, but no disposable Machine has been tried on a laptop yet.
- **Added:** a Machine whose specification says `gpu_lease: optional` is now recognised in
  both of its forms, with the GPU and without it, and every operation says which one it
  holds. A difference from both in anything Custosphera checks is refused, a host device or
  CPU pinning left in the form without the GPU included. A start without an explicit
  choice keeps the form it finds.
- **Added:** the host desktop and the desktop of a Linux Machine now install Waypipe, and
  the host also installs bubblewrap, to prepare for a Machine's applications as windows on
  the host. Nothing uses them yet, and an existing Machine gets Waypipe when its desktop
  profile is applied again.
- **Added:** New Machine offers **Gaming (dirty)**: a Machine with the graphics card for
  mods and third-party launchers, with Lutris and Wine installed and a disk of at least
  100 GiB in every size. Never sign in there with an account that owns purchases. After it
  has used the graphics card, clean and dev Machines need a restart of the computer to use
  it. It passes the automated tests, but nobody has played on one yet. See
  [the guide](docs/first-machine.md#mods-and-other-launchers).
- **Fixed:** connecting to a Machine with an ordinary `ssh` no longer breaks its next
  start. Custosphera now keeps the Machines' host keys in a file of its own,
  `~/.ssh/hyperlab_known_hosts`, and neither needs nor changes your `~/.ssh/known_hosts`.
- **Added:** the host can tell which Machine an application window belongs to, from the
  program it started for that Machine, and never from the window's title or name. No
  command opens such a window yet, so a Machine still opens as a whole desktop.
- **Changed:** when a Machine that may use the GPU received it while already running, and
  the recorded trust level is not that Machine's own, `hyperlabctl doctor` now names it and
  the GPU state reads unknown, reboot to reset. Before, the recorded level was shown as if
  it were still right.
- **Added:** New Machine offers **Gaming (clean)**: a Machine with the graphics card for
  the official stores, with Steam and Heroic installed and a disk of at least 100 GiB in
  every size. You sign in by yourself. It passes the automated tests, but nobody has
  played on one yet. See [the guide](docs/first-machine.md#a-machine-for-games).
- **Added:** the program that will let the application windows of a Linux Machine draw and
  type on the host, and nothing else: what is copied in a Machine can be pasted in its
  other windows, and never on the host or in another Machine. No command uses it yet, so a
  Machine still opens as a whole desktop.
- **Changed:** when a Machine that may use the GPU received it while already running, and
  the recorded trust level is not that Machine's own, `hyperlabctl doctor` now names it and
  the GPU state reads unknown, reboot to reset. Before, the recorded level was shown as if
  it were still right.
- **Changed:** new and reconfigured Machines cannot suspend themselves to memory or to disk:
  a Machine asleep that way cannot be asked to shut down. An existing Machine takes this
  when the platform next redefines it, for example at a reconfigure or reset. A Machine may
  still idle by itself in ways this does not cover.
- **Changed:** a Machine that may use the GPU but starts without any host device no
  longer changes which Machines may use the GPU until the next reboot, and is not refused
  because of an earlier one. No Machine starts that way yet: this prepares the choice of
  starting with or without the GPU.
- **Added:** a hand-written Machine specification may say `gpu_lease: optional`, for a Linux
  Machine meant to run with the GPU or without it. Both forms of its virtual machine are
  now defined, but such a Machine is still always created with the GPU: there is no choice yet.
- **Changed:** the plan for opening a Linux Machine's terminal, files and browser as
  windows on the host is decided, with what it costs in security. Nothing of it is built
  yet: a Machine still opens as a whole desktop.
- **Changed:** creating a graphical Machine with its own GPU no longer stops half way when
  its new kernel or the NVIDIA driver needs a restart. The profile restarts the Machine by
  itself, at most twice, so its screen can go black. Once the creation has ended and its
  access is closed, the profile never restarts it: it stops and asks you to. A Machine set
  up by hand and never closed still counts as being created: close its access, or save your
  work, before you apply a profile to it.
- **Changed:** a network whose port isolation was changed outside the platform, for
  example with `virsh net-edit`, now counts as drift. While that network is active the
  apply refuses until the maintenance run, as for any other change.
- **Changed:** creating a Machine asks for the host password once, not twice. Publishing
  the new Machine's inventory runs as you and never needed it. Apply the host
  configuration before you create the next Machine: until then the creation stops before
  its first step.
- **Fixed:** a power loss or a killed run during a Machine start no longer blocks the
  starts that follow a reboot. The locks that keep two Machine operations apart now end
  with the boot that took them. Update a host only while no Machine operation runs: the
  older and the newer code do not see each other's locks. See
  [the write-up](problems/start-locks-outlived-a-boot.md#updating-a-host-that-ran-the-older-code).
- **Changed:** the domain checks refuse a Machine whose network interface turns port
  isolation off, because its neighbours could then reach it even on a network that
  isolates its ports. Before, that setting was not looked at.

## 2026-12-25

- **Fixed:** applying the host configuration no longer fails now and then while the
  desktop shell restarts. If the shell does not come back within 30 seconds, the apply
  says that, instead of an error about a missing process.
- **Added:** a Machine does not start while the firewall rules that isolate the guests
  are not loaded: the start is refused with one line that says how to load them.
  Installing this restarts libvirt, so stop every Machine before the next apply.
- **Changed:** on the Predator, whose Super key does not work, Caps Lock is a second
  Super key and no longer toggles capitals. The lock screen and the key sheet say so
  there; every other computer keeps its keys.
- **Fixed:** a Machine attached to two networks keeps both in the Machine inventory. It
  still reads as a configuration that drifted, and gains no trust and no action.
- **Fixed:** a test scene used a name that the older Qt of Ubuntu 26.04 refuses, which
  stopped the automated checks there. The check for such names now also reads the
  scenes written inside the Python tests.
- **Fixed:** in a small window every detail of a network on the Sfere page can be read:
  they scroll when they do not fit. From about 1280x720, or half of a 1920x1080 screen,
  the names and states of the host and the networks are no longer drawn over each other.
- **Changed:** applying the host configuration spends far less time on the shell's files:
  they are compared all at once, and copied only when one of them is different. An apply
  that would change a shell with open Machine connections still stops before it changes
  anything.
- **Fixed:** any key or pointer movement turns the laptop's panel back on, locked or
  not. Before, a program that held off idle for a moment could leave it black.
- **Fixed:** a wallpaper just chosen is no longer replaced by an older one when the
  wallpaper daemon restarts, and an unclear saved choice shows the Product wallpaper.
- **Changed:** the compositor adapter can report a bare desktop and the pointer to
  the shell; nothing uses it yet.
- **Changed:** the telemetry bridge can report whether the shell draws only on the
  integrated graphics; nothing uses it yet.
- **Changed:** the shell carries the Guardian's shader; the desktop does not use it yet.
- **Fixed:** the first workspace tab is called Sfere again; Custosphera is the product,
  Sfere its networks view.
- **Fixed:** the clipboard goes only to the Machine you chose. Super+Shift+V now opens
  with no Machine highlighted, and the highlight no longer moves by itself when the list
  is refreshed, grows, scrolls or opens under the pointer. If the Machine has stopped or
  changed network when you press Enter, as the shell last read it (up to about 30 seconds
  before), nothing is sent and the message says to choose again. The message after a send
  also names the network. With the mouse, the first click on a row that is not highlighted
  only chooses it.
- **Fixed:** in the launcher, a refresh no longer takes you back to the first row, and a
  click inside its card that is not on a row no longer closes it.
- **Fixed:** the check of the Super+Print report no longer waits for a program left
  behind by a `timeout` command that, when it has to kill, kills only what it started,
  as the one of Ubuntu 26.04 does by its source. The key itself works as before.
- **Fixed:** a laptop used on Wi-Fi without a network cable now sets its clock.
  Before, the empty wired port made it count as offline, so it never asked for the time.
- **Changed:** when focus moves, the window border takes the new network's colour at
  once instead of fading through colours that belong to no network.
- **Changed:** windows, panels and workspaces move in about a sixth of a second
  instead of almost a second.
- **Fixed:** on a busy laptop the keyboard and the border of a host window no longer
  flicker between the Host colour and none. The colour still goes as soon as the
  host cannot prove the window in time, and now comes back once the proofs have held
  for five seconds, or for longer, up to forty, when that keeps happening. A window
  that reaches a Machine still shows its network at once.
- **Fixed:** the words of the desktop's buttons stand in the middle of the button, not
  a few pixels too high, and the buttons on the first card of USB devices and Workbench
  show their bottom edge again.
- **Fixed:** the button that shows the Machines as cards, and the applications in the
  launcher, drew a bug with a tick; they now draw a grid. Lock, Suspend, Reboot and
  Log out each have their own icon, and the power sign is left for power.

## 2026-12-24

- **Added:** Super+Print keeps a report of what looks wrong on the screen: a picture,
  one line you type, the open page, whose the focused window is and the last lines of
  the keyboard colour service, all from the moment you pressed it. Reports stay on the
  laptop, in a private folder, and are never copied or sent. Escape keeps nothing. At
  200 reports the key asks you to remove some: it never deletes one by itself.
- **Added:** the guide to the first Machine now says where your own accounts go: one
  Machine for money and identity, one for everything else of yours, both on the clean
  network. It explains why the first never uses the dedicated GPU, and how to make and
  open them.
- **Added:** New Machine now offers a Personal Workstation: a desktop for your own
  accounts (bank, public administration, mail, password manager) on the clean network.
  It does not use the dedicated GPU, so it can run while another Machine has it. Its
  desktop, Firefox and KeePassXC are downloaded the first time it is set up, which
  needs a working internet connection and takes a while.
- **Added:** the disposable browser has a recipe and a capture procedure: Firefox alone,
  full screen, under an account that cannot log in or administer the Machine, with a
  home kept in memory. The image is not built or tried yet, so the disposable browser
  is still not offered.
- **Fixed:** the installer's own checks no longer depend on where the system keeps
  its disk listing program. Ubuntu 26.04 lets that program read only the real
  hardware, so four checks that give it made-up disks saw none and failed.
- **Changed:** the check of a Machine's memory at start runs in four parts side by
  side, so a full verification ends sooner.

## 2026-12-23

- **Added:** a poweroff or reboot of the host can now ask the running system Machines
  to shut down, and force off what still runs after 120 seconds. It is a separate step
  for now, not part of the ordinary update, and it counts from the next start of
  libvirt, in practice the next restart of the host. The Machines are asked one at a
  time, and none after the first request that fails. A Machine started after the
  shutdown began is not asked. Nothing is asked when the shutdown does not go through
  the system's login manager.
- **Changed:** a workstation Template may now offer the clean network as well as dev,
  so a workstation for personal accounts can live where nothing untrusted runs. The
  Templates that come with Custosphera keep the networks they had.
- **Changed:** the rules for Templates now let server, workstation and disposable
  Templates offer the clean, dev, dirty and services networks. The lab network stays
  closed to workstations. Each Template still offers only what its image allows, so the
  choices when you create a Machine are the same as before.
- **Added:** a faster way to run every check before a change is accepted: several
  run at the same time, and simple mistakes show up in the first seconds. It runs the
  same checks as the complete verification and gives the same answer.
- **Fixed:** updating a laptop that already has the right Looking Glass source no longer
  needs GitHub for it. Before, losing the network at that moment stopped the update
  halfway. A first installation still needs it.
- **Changed:** on Hyprland only the window you are using now shows the colour of its
  network on its border; the others share one quiet border. Super+N shows the network
  of every window for a few seconds, or until you press it again, also while a
  fullscreen Machine has the keyboard.
- **Changed:** the coloured ring around a fullscreen window now appears for a few
  seconds with the name of the Machine and its network, then leaves the picture free.
  It stays when the host cannot place the window, or when the keyboard light is not
  confirmed to show that Machine's network. You can also choose to always keep it.
- **Changed:** while the host is locked, a keyboard that follows the focused window
  shows your own colours. If you see the colour of a network there, or a ring around
  the lock screen, do not type the host's password: a Machine may have drawn it.
- **Changed:** the bar says "Not verified" for a window that cannot be checked, and
  keeps to one line.
- **Fixed:** the keyboard no longer stays Host grey after you go back to a Machine, and
  its colour returns by itself after the keyboard could not be reached for a moment.
- **Changed:** drawing the product wallpapers again from source is faster, and gives
  exactly the same pictures.
- **Fixed:** a Machine that libvirt would start by itself, always or only the next
  time, is now refused by every operation on it when its settings do not ask for that.
  Before, this was never noticed. The message gives the command that puts it right.
- **Added:** a personal desktop for a workstation on the clean network, for your bank,
  SPID, public administration and mail. It installs Firefox and KeePassXC, has the look
  of the clean network, and leaves out the development tools and the game stores. No
  Template offers it yet: for now you apply its playbook by hand.

## 2026-12-22

- **Fixed:** the graphical installer no longer erases the disk when `/mnt` or an
  encrypted volume it needs is already in use: it stops first and says how to release
  it, and after a failed installation it no longer unmounts or closes what it did not
  open. It also stops when a disk listing contradicts itself, and an installer medium
  is no longer built with a repository copy that could not be cloned.
- **Fixed:** after a failed installation the graphical installer names the step that
  failed. On a busy computer it could name the step before it.

## 2026-12-21

- **Fixed:** a Machine with automatic memory now takes into account how much memory
  is free when it starts, and leaves 3 GiB for the host on both laptops. If it has to
  start smaller, it says so, and keeps that size until you reconfigure it. If it cannot
  start, the message says whether programs on the host or other virtual machines are in
  the way. If a start dies because the host ran out of memory, it says that too.
- **Fixed:** a Machine that was given an extra disk outside Custosphera is now refused
  by every operation on it. If making its memory smaller fails, the Machine gets its
  earlier definition back, or you are warned not to start it.
- **Fixed:** settings that give the same value twice are now refused. Before, the last
  one won.
- **Fixed:** a Machine with a fixed size above the automatic maximum now starts
  unchanged, as long as it fits.
- **Fixed:** a virtual disk that points to a separate data file, or to a parent
  image nobody planned, is now refused before the host works on it. This covers
  inspecting a Machine's disk, growing it, backing up or restoring a service, and
  building a Golden Image.
- **Fixed:** the Machines view shows a provisioning that is still running as work in
  progress; only one that stopped shows a warning. When you started it from the
  desktop, its operation window is one click away. A Machine whose virtual machine is
  gone reads "Not created" instead of "Provisioned", and its disabled operations say so
  too. The command that resumes a provisioning says when to start the Machine first.
- **Fixed:** a disk check that ends late can no longer replace the installation page
  with the refusal page, and Retry offers a disk only after the computer has been
  checked again. A disk needs 3 GiB beyond the boot partition, even in test mode. A
  device of the supported laptop found twice is refused, even when another one is
  missing; once one laptop is complete, devices of other laptops are not looked at. An
  ordinary medium can no longer be built with the test flag in its boot entry.
- **Fixed:** the graphical installer asks for the disk again when a check finds it
  changed or cannot read the disks, and forgets the passwords after a refusal or a
  failed attempt. The terminal route says so when test mode accepted the computer, and
  an installer medium is no longer built when its laptop list differs from the
  repository copy it carries.

## 2026-12-20

- **Changed:** on the front page, looking at an update and applying it are now two
  separate steps. Each step stops at the first thing that fails: a missing folder, a
  missing settings file, a graphics card it does not recognise. Applying an update
  checks these again.
- **Fixed:** stopping a virtual machine in your own user session no longer asks for
  the host password. When a Machine of the system stops, the host first confirms
  that it is keeping the laptop awake for it, and only then lets go.
- **Fixed:** setting the host's clock back no longer leaves an operation on a Machine
  unfinished. Before, the Machine stayed busy and the next operations were refused until
  the clock caught up. The desktop also no longer takes an old reading for a
  confirmation, or shows an outdated one as current, because the clock moved.
- **Fixed:** the grey border of a Host window no longer disappears for a moment when a
  command starts in it just as another program ends. The same timing could leave the
  border grey when a new background program connected to a Machine.
- **Fixed:** the graphical installer now refuses any computer that is not one of the
  supported laptops, before it offers a disk: it shows one page with the reasons and
  erases nothing. It also asks for 64-bit UEFI with Secure Boot off, 8 GiB of memory
  and a 120 GB internal disk. Only internal disks are offered, so a USB disk that
  presents itself as fixed can no longer be chosen as the target, and the terminal
  route that works from a reviewed plan refuses the same computers. The installer
  stops before erasing anything if the confirmed disk or its partitions change, and a
  disk scan that ends on the summary page asks for the confirmation again.
- **Added:** a virtual machine can use the installer with
  `custosphera.unsupported=test` on the kernel command line. Every page shows a red
  warning and disk confirmation is still required.
- **Changed:** the first start takes the laptop profiles only from the reviewed list
  in the repository. A list supplied through Ansible variables is refused, because the
  installer could not have checked the computer against it.

## 2026-12-19

- **Added:** one command redraws the two pictures of the desktop on these pages. It
  replaces both or neither, also when you stop it halfway.
- **Added:** the host now sets its clock from the network, at once and at every start,
  so its logs agree with those of its Machines. It only asks for the time and answers
  nobody. If another program already sets the clock, you can say so in the settings
  for that computer. A computer that Custosphera does not recognise is refused before
  its clock is touched, also when you install only the support for virtual machines.
- **Fixed:** the front page now has separate update commands for each way of
  installing, because the wrong ones can set up another account. It also says that
  the graphical installer checks the graphics card only after erasing the disk, and
  what a new computer needs before its first Machine.

## 2026-12-18

- **Fixed:** Custosphera's own panel now reads as Host, also while it is busy with
  Machines. On Hyprland its border is grey. The keyboard lights turn grey too, but
  only if you have set them to follow the window you are using, which is off by
  default. The panel is recognised by how it was installed and started, not by its
  name. Another program that uses the same name, or a panel changed by a personal
  setting, reads as not recognised.
- **Fixed:** on Hyprland, the border of a window that has just become a Host window,
  for example when its SSH session ends, turns grey at once. Before, it could first
  show the tone of a window that cannot be placed.
- **Fixed:** after an update, the service that colours the window borders on Hyprland,
  and the keyboard lights if you let them follow the window, uses the new code
  within a few seconds, without logging out. This works from your next login on. An
  update that cannot be loaded is ignored, and the version that is running goes on.
  One that loads and then fails leaves the borders without network colours until a
  working update arrives.

## 2026-12-17

- **Changed:** the front page is shorter and shows the desktop. The longer lists
  moved to a [documentation index](docs/README.md), and this page now lists
  changes by day.
- **Changed:** the top bar now says Host, in grey, for a window of the laptop
  itself once it is shown to reach no Machine. If you open an SSH session to a
  Machine in it, the bar changes within about a second. A window that cannot be
  checked still reads as not recognised. The keyboard lights follow the same rule
  when they show the network in use.
- **Changed:** on Hyprland, the borders of windows you are not using now show the
  colour of their network too. Grey is a window of the laptop itself, and a light
  neutral tone is a window that cannot be placed. A soft halo marks the window you
  are using. At most 32 windows are coloured at a time. Sway keeps its neutral
  borders.
- **Changed:** a helper program that a window leaves running, such as a browser's
  crash handler, is now checked too, instead of making the window read as not
  recognised. Asking the system to wait before a shutdown no longer does so
  either. Chrome and Firefox still read as not recognised for other reasons, and so
  does a terminal that either was opened from.
- **Fixed:** the installation commands on the front page now come after the step
  that creates your account, and use your settings. Run earlier, or from another
  folder, they stopped halfway.
- **Fixed:** on Hyprland, the grey border of a Host window no longer flashes when the
  window keeps changing its title, as a terminal does. Nor do the keyboard lights, if
  you have set them to follow the window you are using. Checking a
  window also takes about a quarter of the processor time it took, and Host windows
  are not checked while the screen is locked or off.

## 2026-12-15

- **Added:** the Machines page shows the real name of the host computer.
- **Added:** a Machine set up by hand can be checked with **Verify** and then reads
  "Verified · set up by hand". If the check finds that setup access is still
  open, the page offers **Close access**. You can start an unverified Machine as
  before.

## 2026-12-14

- **Changed:** Trust Model is now the only desktop theme. A computer that used
  one of the removed colour themes switches to it.
- **Changed:** the login screen shows Custosphera, with two sessions. A new
  installation lists Custosphera Hyprland first and Custosphera Sway second.
- **Fixed:** running the tests could stop new X11 applications from opening until
  the next login.

## 2026-12-09

- **Changed:** new Guardian wallpapers for the host and the Machines, and a new
  lock screen image.

## 2026-12-08

- **Added:** the graphical installer now sets up the whole platform. After the
  first restart it finishes by itself and opens the Hyprland login. If a step
  fails, it shows the reason and can be retried.
- **Added:** new Custosphera logo and tagline, "Guardian of Spheres".
- **Changed:** a new installation starts Hyprland by default. An existing choice
  is kept.
- **Changed:** the graphical installer asks you to tick a box before it erases
  the disk, instead of typing the disk's name.
- **Changed:** the project page and the installer's pages now state the current
  licence, GPL-3.0-or-later.
- **Fixed:** after installation, the installer asks the computer to start the new
  disk first, even with the installer stick still plugged in. This can fail, and
  the installer may then start again.

## 2026-12-07

- **Added:** a graphical installer, in Italian and English. It joins a Wi-Fi
  network, installs the encrypted system and shows its progress. It has been
  tried in a virtual machine; no laptop result is published.
- **Added:** the installer medium includes Wi-Fi and AMD graphics firmware.
- **Changed:** the installer, the platform and the hardware results now live in one
  repository, with their history.

## Before 2026-12-07

Earlier work, grouped by area.

**Installer**

- Installs Arch Linux on an encrypted disk. A second disk can be encrypted and
  kept for virtual machines. Swap stays in memory.
- A normal run only shows what would happen. A real run erases each disk you
  confirm. Another disk with the same partition labels is left alone.
- Creates Secure Boot keys and signs the boot files. Turning Secure Boot on in
  the firmware is still done by hand.

**Host**

- Recognises the graphics cards of the two reference laptops and stops on any other,
  unless you choose the profile that does not lend the graphics card. It does not
  check the laptop model.
- Sets up five networks that cannot reach each other. A virtual machine can ask
  the host only for an address and for names.
- Lends the NVIDIA GPU to one Machine at a time. Each Machine that can use it
  has a GPU trust level, which is set separately from its network. Until the next restart
  of the laptop, the GPU can pass only to a Machine with an equal or lower level.
- Refuses to keep virtual machines, or swap, on storage that is not encrypted.
- Keeps the laptop awake while a Machine uses the GPU, or another device of the
  laptop that was handed to it.
- Offers Hyprland as the main desktop and Sway as the second choice.

**Images and Machines**

- Checks every image against its recorded checksum before using it.
- The Workbench turns a prepared virtual machine into a reusable image. It removes
  the ordinary accounts, their home folders and known sensitive files from the copy.
  It does not find private files kept in other places.
- Machines can be created from the desktop or the command line. If the setup
  stops, it can continue from the failed step.
- Arch and Fedora servers are reached over SSH. The host learns their key without
  trusting the network.
- A disposable Machine discards the changes to its virtual disk when it stops.

**Workstation inside a Machine**

- Groups work into Desks and projects, with a launcher, a list of keys and quiet
  mode. If this desktop fails, a simple bar replaces it.
- Text goes from the host to a Machine only when you send it. There is no shared
  clipboard, shared folder or microphone.

**Fixes to checks that let too much through**

- The Debian image was said to include a tool that it lacks. Debian servers are a
  draft until a complete image exists.
- The GPU rule could be lost when its record was not written. The start is now
  refused.
- A diagnostics archive could keep parts of a password. Secrets are now removed
  before any text is shortened.
