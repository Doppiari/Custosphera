"""What woke `watch`: the libvirt event itself, and the GPU facts it confirms.

Every host here is a RecordedRunner. The event text is what virsh prints under
the C locale; the reads before and after a wake-up are the recorded host.
"""

import io
import json
import os
from contextlib import redirect_stdout

import world
from harness import check, equals
from hyperlabctl.cli import main
from hyperlabctl.commands.waybar import FIELDS
from hyperlabctl.events import parse_events
from hyperlabctl.providers.gpu import read_refusal

EVENT_60 = world.VIRSH + ["event", "--all", "--timeout", "60"]
GPU = "win11clean-valley"
FUNCTIONS = ["0000:01:00.0", "0000:01:00.1"]

RUNNING = [{"name": GPU, "state": "running", "memory_mb": 6144, "vfio": True},
           {"name": "debian-dev", "state": "shut off", "memory_mb": 1024, "network": "dev"}]
STOPPED = [{"name": GPU, "state": "shut off", "memory_mb": 6144, "vfio": True},
           {"name": "debian-dev", "state": "shut off", "memory_mb": 1024, "network": "dev"}]

REFUSAL_REASON = ("gpu-handoff: REFUSING win11clean-valley (clean/3): GPU held at "
                  "trust 1; trust only rises through a reboot")


def _run(argv, ctx):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = main(argv, ctx=ctx)
    return code, [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]


def _watch(ctx, field="trust", cycles=2):
    return _run(["watch", "--field", field, "--max-cycles", str(cycles)], ctx)


def _woken_by(domains, *lines):
    ctx = world.build(domains=domains, trust=3)
    ctx.runner.register(EVENT_60, world.event_output(*lines))
    return ctx


def _event(kind, domain, event, detail):
    return {"kind": kind, "domain": domain, "event": event, "detail": detail}


def _write_refusal(ctx, text, mode=0o644):
    path = ctx.config.path("gpu_handoff_refusal")
    path.write_text(text)
    path.chmod(mode)
    return path


# -- contract 1: the 009 reproduction now differs ---------------------------

def test_a_reboot_and_a_heartbeat_differ_in_the_event_for_every_field():
    for field in FIELDS:
        _, rebooted = _watch(_woken_by(RUNNING, "event 'reboot' for domain '%s'" % GPU), field)
        _, heartbeat = _watch(world.build(domains=RUNNING, trust=3), field)
        equals("%s_line_counts" % field, (len(rebooted), len(heartbeat)), (2, 2))
        check("%s_payloads_differ" % field, rebooted[1] != heartbeat[1])
        equals("%s_reboot_wake" % field, rebooted[1]["wake"], "event")
        equals("%s_reboot_event" % field, rebooted[1]["events"],
               [_event("rebooted", GPU, "reboot", None)])
        equals("%s_heartbeat_wake" % field, heartbeat[1]["wake"], "heartbeat")
        equals("%s_heartbeat_events" % field, heartbeat[1]["events"], [])
        # Only the event distinguishes them: the status itself is the same.
        rest = [{key: value for key, value in line.items() if key not in ("wake", "events")}
                for line in (rebooted[1], heartbeat[1])]
        equals("%s_same_status" % field, rest[0], rest[1])
        equals("%s_first_line_is_the_start" % field,
               (rebooted[0]["wake"], rebooted[0]["events"]), ("start", []))


def test_the_existing_payload_keys_are_kept():
    _, plain = _run(["waybar", "--field", "trust"], world.build(domains=RUNNING, trust=3))
    _, watched = _watch(world.build(domains=RUNNING, trust=3))
    equals("waybar_keys_kept", {key: watched[1][key] for key in plain[0]}, plain[0])
    equals("watch_adds_three_keys", set(watched[1]) - set(plain[0]),
           {"wake", "events", "gpu_transaction"})


# -- contract 2: one event per kind ------------------------------------------

def test_each_lifecycle_kind_yields_that_kind_and_that_domain():
    cases = {
        "started": ("event 'lifecycle' for domain 'debian-dev': Started Booted",
                    _event("started", "debian-dev", "lifecycle", "Booted")),
        "stopped": ("event 'lifecycle' for domain 'debian-dev': Stopped Shutdown",
                    _event("stopped", "debian-dev", "lifecycle", "Shutdown")),
        "destroyed": ("event 'lifecycle' for domain 'debian-dev': Stopped Destroyed",
                      _event("stopped", "debian-dev", "lifecycle", "Destroyed")),
        "rebooted": ("event 'reboot' for domain 'debian-dev'",
                     _event("rebooted", "debian-dev", "reboot", None)),
    }
    for name, (line, expected) in cases.items():
        code, lines = _watch(_woken_by(RUNNING, line))
        equals("%s_exit" % name, code, 0)
        equals("%s_wake" % name, lines[1]["wake"], "event")
        equals("%s_event" % name, lines[1]["events"], [expected])


def test_an_unparsable_event_is_unknown_with_no_domain():
    for name, line in {"garbage": "something libvirt never prints",
                       "no_domain": "event 'lifecycle' for domain '': Started Booted",
                       "no_quote": "event 'reboot' for domain debian-dev"}.items():
        _, lines = _watch(_woken_by(RUNNING, line))
        equals("%s_wake" % name, lines[1]["wake"], "event")
        equals("%s_unknown" % name, lines[1]["events"], [_event("unknown", None, None, None)])
    ctx = world.build(domains=RUNNING, trust=3)
    ctx.runner.register(EVENT_60, (0, ""))
    _, lines = _watch(ctx)
    equals("empty_event_output_unknown", lines[1]["events"],
           [_event("unknown", None, None, None)])


def test_a_timeout_carries_no_event():
    for name, output in {"both_lines": "event loop timed out\nevents received: 0\n",
                         "count_only": "events received: 0\n",
                         "timeout_only": "event loop timed out\n"}.items():
        ctx = world.build(domains=RUNNING, trust=3)
        ctx.runner.register(EVENT_60, (1, output))
        code, lines = _watch(ctx, cycles=3)
        equals("%s_exit" % name, code, 0)
        equals("%s_wakes" % name, [line["wake"] for line in lines],
               ["start", "heartbeat", "heartbeat"])
        check("%s_no_events" % name, all(line["events"] == [] for line in lines))
        check("%s_no_facts" % name,
              all(line["gpu_transaction"]["facts"] == [] for line in lines))


def test_a_libvirt_error_still_ends_the_stream_without_an_event_line():
    ctx = world.build(domains=RUNNING, trust=3)
    ctx.runner.register(EVENT_60, (1, "error: failed to connect to the hypervisor\n"))
    code, lines = _watch(ctx, cycles=3)
    equals("error_exit", code, 2)
    equals("error_only_the_start_line", [line["wake"] for line in lines], ["start"])


def test_the_parser_reads_only_what_the_line_states():
    parsed = parse_events(
        "event 'lifecycle' for domain 'arch-dev-vfio': Suspended Paused\n"
        "event 'lifecycle' for domain 'a': Started Booted': Stopped Destroyed\n"
        "event 'agent-lifecycle' for domain 'x': state: 'connected' reason: 'channel event'\n"
        "event 'lifecycle' for domain 'debian-dev': Stopped API error\n"
        "events received: 4\n")
    equals("other_lifecycle_keeps_domain", parsed[0],
           _event("other", "arch-dev-vfio", "lifecycle", "Suspended Paused"))
    # libvirt details never contain a quote: the last "': " ends the name.
    equals("quoted_name_is_data", parsed[1],
           _event("stopped", "a': Started Booted", "lifecycle", "Destroyed"))
    # The free text of other events cannot delimit the name: no guess.
    equals("other_event_names_no_domain", parsed[2],
           _event("other", None, "agent-lifecycle", None))
    equals("multiword_detail", parsed[3],
           _event("stopped", "debian-dev", "lifecycle", "API error"))
    equals("trailer_is_not_an_event", len(parsed), 4)


def test_an_event_domain_never_reaches_a_command():
    ctx = _woken_by(RUNNING, "event 'lifecycle' for domain 'ghost; rm -rf x': Started Booted")
    _, lines = _watch(ctx)
    equals("ghost_reported", lines[1]["events"][0]["domain"], "ghost; rm -rf x")
    check("ghost_never_in_argv",
          not any(any("ghost" in part for part in call) for call in ctx.runner.calls),
          ctx.runner.calls)


# -- contract 3: lent, returned and refused ----------------------------------

def test_a_confirmed_start_of_the_holder_lends_the_gpu():
    ctx = _woken_by(STOPPED, "event 'lifecycle' for domain '%s': Started Booted" % GPU)
    world.after_events(ctx, {("domstate", GPU): "running\n"})
    _, lines = _watch(ctx, field="gpu")
    equals("lent_before_nothing", lines[0]["gpu_transaction"]["facts"], [])
    equals("lent_fact", lines[1]["gpu_transaction"]["facts"],
           [{"fact": "lent", "domain": GPU, "devices": ["0000:01:00.0"]}])
    equals("lent_owner_read_after", lines[1]["owner"], GPU)


def _rebind(ctx, driver):
    """The host gives the functions to `driver` once the event has passed."""
    sysfs = ctx.config.path("sysfs_pci")
    target = sysfs.parent / "drivers" / driver
    target.mkdir(parents=True, exist_ok=True)
    for address in FUNCTIONS:
        link = sysfs / address / "driver"
        link.unlink()
        link.symlink_to(target)


def test_a_confirmed_stop_of_the_holder_returns_the_gpu_with_the_drivers_read_after():
    for detail in ("Destroyed", "Shutdown"):
        ctx = _woken_by(RUNNING, "event 'lifecycle' for domain '%s': Stopped %s" % (GPU, detail))
        world.after_events(ctx, {("domstate", GPU): "shut off\n",
                                 "then": lambda ctx=ctx: _rebind(ctx, "nvidia")})
        _, lines = _watch(ctx, field="gpu")
        equals("returned_%s" % detail, lines[1]["gpu_transaction"]["facts"],
               [{"fact": "returned", "domain": GPU, "detail": detail,
                 "drivers": dict.fromkeys(FUNCTIONS, "nvidia")}])


def test_the_event_names_the_domain_not_the_inventory():
    # The GPU holder runs throughout; the event is about another domain.
    ctx = _woken_by(RUNNING, "event 'lifecycle' for domain 'debian-dev': Started Booted")
    world.after_events(ctx, {("domstate", "debian-dev"): "running\n"})
    _, lines = _watch(ctx, field="gpu")
    equals("event_domain", [event["domain"] for event in lines[1]["events"]], ["debian-dev"])
    equals("no_lent_for_a_non_holder", lines[1]["gpu_transaction"]["facts"], [])

    ctx = _woken_by(RUNNING, "event 'lifecycle' for domain 'debian-dev': Stopped Destroyed")
    _, lines = _watch(ctx, field="gpu")
    equals("no_return_for_a_non_holder", lines[1]["gpu_transaction"]["facts"], [])


def test_a_start_and_stop_in_one_wake_confirm_nothing():
    ctx = _woken_by(STOPPED,
                    "event 'lifecycle' for domain '%s': Started Booted" % GPU,
                    "event 'lifecycle' for domain '%s': Stopped Destroyed" % GPU)
    _, lines = _watch(ctx, field="gpu")
    equals("both_events_reported", [event["kind"] for event in lines[1]["events"]],
           ["started", "stopped"])
    equals("nothing_confirmed", lines[1]["gpu_transaction"]["facts"], [])


def test_a_refusal_the_hook_recorded_carries_its_domain_and_reason():
    ctx = world.build(domains=RUNNING, trust=1)
    _write_refusal(ctx, "domain %s\nat 1764500000\nreason %s\n" % (GPU, REFUSAL_REASON))
    _, lines = _watch(ctx, field="gpu")
    for line in lines:
        equals("refused_recorded", line["gpu_transaction"]["refused"],
               {"state": "recorded", "domain": GPU, "at": 1764500000,
                "reason": REFUSAL_REASON})
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        main(["--json", "status"], ctx=ctx)
    equals("status_gpu_refused", json.loads(buffer.getvalue())["gpu"]["refused"]["reason"],
           REFUSAL_REASON)


def test_no_record_reports_no_refusal():
    _, lines = _watch(world.build(domains=RUNNING, trust=1))
    for line in lines:
        equals("refused_none", line["gpu_transaction"]["refused"], {"state": "none"})


def test_an_untrustworthy_record_is_unknown_never_none_or_recorded():
    good = "domain %s\nat 1764500000\nreason %s\n" % (GPU, REFUSAL_REASON)
    malformed = {
        "missing_reason": "domain %s\nat 1764500000\n" % GPU,
        "reordered": "at 1764500000\ndomain %s\nreason %s\n" % (GPU, REFUSAL_REASON),
        "bad_domain": "domain ../x\nat 1764500000\nreason %s\n" % REFUSAL_REASON,
        "bad_time": "domain %s\nat soon\nreason %s\n" % (GPU, REFUSAL_REASON),
        "empty_reason": "domain %s\nat 1764500000\nreason \n" % GPU,
        "extra_line": good + "domain debian-dev\n",
        "control_character": good.replace("reboot", "reboot\x1b[2J"),
        "not_utf8": None,
    }
    for name, text in malformed.items():
        ctx = world.build(trust=1)
        path = ctx.config.path("gpu_handoff_refusal")
        if text is None:
            path.write_bytes(b"domain x\xff\n")
        else:
            path.write_text(text)
        equals("%s_unknown" % name, read_refusal(path, expected_uid=os.getuid())["state"],
               "unknown")

    ctx = world.build(trust=1)
    path = _write_refusal(ctx, good, mode=0o664)
    equals("group_writable_unknown", read_refusal(path, expected_uid=os.getuid())["state"],
           "unknown")
    path.chmod(0o644)
    equals("foreign_owner_unknown", read_refusal(path, expected_uid=os.getuid() + 1)["state"],
           "unknown")
    equals("good_record_recorded", read_refusal(path, expected_uid=os.getuid())["state"],
           "recorded")

    target = path.with_name("elsewhere")
    path.rename(target)
    path.symlink_to(target)
    equals("redirected_record_unknown", read_refusal(path, expected_uid=os.getuid())["state"],
           "unknown")

    path.unlink()
    path.mkdir()
    equals("directory_unknown", read_refusal(path, expected_uid=os.getuid())["state"],
           "unknown")

    ctx = world.build(trust=1)
    real = ctx.config.path("gpu_handoff_refusal").parent / "real-state"
    real.mkdir()
    (real / "refused").write_text(good)
    (real / "refused").chmod(0o644)
    redirected = ctx.config.path("gpu_handoff_refusal").parent / "state"
    redirected.symlink_to(real)
    equals("redirected_directory_unknown",
           read_refusal(redirected / "refused", expected_uid=os.getuid())["state"], "unknown")
    equals("missing_directory_none",
           read_refusal(real / "absent" / "refused", expected_uid=os.getuid()),
           {"state": "none"})


# -- contract 4: no event is ever inferred from two reads --------------------

def test_two_differing_reads_without_an_event_yield_no_event():
    ctx = world.build(domains=STOPPED, trust=3)
    world.after_events(ctx, {("domstate", GPU): "running\n"})
    _, lines = _watch(ctx, field="gpu")
    check("the_reads_differ", lines[0]["owner"] != lines[1]["owner"],
          (lines[0]["owner"], lines[1]["owner"]))
    equals("still_a_heartbeat", lines[1]["wake"], "heartbeat")
    equals("no_event_inferred", lines[1]["events"], [])
    equals("no_fact_inferred", lines[1]["gpu_transaction"]["facts"], [])

    ctx = world.build(domains=RUNNING, trust=3)
    world.after_events(ctx, {("domstate", GPU): "shut off\n"})
    _, lines = _watch(ctx, field="gpu")
    equals("no_return_inferred", lines[1]["gpu_transaction"]["facts"], [])
