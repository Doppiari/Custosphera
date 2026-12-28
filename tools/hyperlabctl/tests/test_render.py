"""waybar reads four keys and nothing else. Text output must never raise."""

import json
import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

import world
from harness import check, equals
from hyperlabctl import document
from hyperlabctl.render import (DomainSpheres, _nearest_256, as_text, as_waybar,
                                machine_cards, waybar_field)

RUNNING_VFIO = [{"name": "win11clean-valley", "state": "running",
                 "memory_mb": 6144, "vfio": True}]


def test_waybar_payload_has_exactly_the_four_keys():
    payload = as_waybar(document.build(world.build(domains=RUNNING_VFIO, trust=3)))
    equals("waybar_keys", sorted(payload), ["alt", "class", "text", "tooltip"])


def test_waybar_payload_is_one_json_line():
    payload = as_waybar(document.build(world.build(trust=None)))
    encoded = json.dumps(payload)
    equals("single_line", encoded.count("\n"), 0)


def test_waybar_text_names_the_trust_domain_when_claimed():
    payload = as_waybar(document.build(world.build(domains=RUNNING_VFIO, trust=3)))
    equals("waybar_text", payload["text"], "clean 3")


def test_waybar_text_says_unclaimed_before_the_first_start():
    payload = as_waybar(document.build(world.build(trust=None)))
    equals("waybar_unclaimed", payload["text"], "unclaimed")


def test_waybar_class_escalates_to_error():
    ctx = world.build(domains=[{"name": "rogue-vfio", "state": "running",
                                "memory_mb": 2048, "vfio": True}], trust=None)
    payload = as_waybar(document.build(ctx))
    equals("waybar_class_error", payload["class"], "error")


def test_waybar_class_is_ok_on_a_clean_host():
    ctx = world.build(domains=[], trust=None)
    built = document.build(ctx)
    built["problems"] = []
    equals("waybar_class_ok", as_waybar(built)["class"], "ok")


def test_text_render_never_colours_when_disabled():
    text = as_text(document.build(world.build(domains=RUNNING_VFIO, trust=3)), color=False)
    check("no_escape_codes", "\033" not in text)


def test_text_render_survives_a_fully_degraded_document():
    built = document.build(world.build(trust=None, profile_report=False))
    text = as_text(built, color=False)
    check("degraded_text_not_empty", len(text) > 0)


def test_disabled_domain_spheres_do_not_require_a_checkout():
    spheres = DomainSpheres(None, False, {})
    equals("disabled_domain_prefix", spheres.prefix("dev"), "")
    equals("disabled_external_prefix", spheres.prefix(None), "")


def test_domain_256_conversion_uses_fixed_slots_and_nearest_rgb():
    # Exact greys and cube endpoints, plus a colour whose nearest grey beats
    # every cube entry. The first sixteen slots are terminal appearance.
    for colour, expected in (((0, 0, 0), 16), ((255, 255, 255), 231),
                             ((128, 128, 128), 244), ((95, 135, 175), 67),
                             ((12, 12, 12), 232), ((13, 13, 13), 232)):
        equals("fixed_256_%s" % (colour,), _nearest_256(colour), expected)


def test_status_renderers_still_support_loading_by_filename():
    path = Path(__file__).resolve().parents[1] / "hyperlabctl/render.py"
    spec = importlib.util.spec_from_file_location("standalone_render", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    equals("standalone_status_text", module.as_text({}, color=False),
           "hyperlab  ?  profile unknown")


# The GPU line of a Machine card (ADR 0019). A GPU-capable Machine is a row
# whose `gpu_lease` is one of the two words the domain provider publishes.
HELD = "GPU held"
UNKNOWN = "GPU assignment unknown"
CONFIGURED = "Passthrough configured"
NONE = "No passthrough configured"
WITHOUT = "Running without the GPU"
EITHER = "Starts with or without the GPU"

# Every state libvirt names for a domain that does not run. `unknown` is the
# tool's own word for a state it could not read, and is asked before these.
NOT_RUNNING = ("shut off", "crashed", "paused", "in shutdown", "pmsuspended")

# What is not a lease: no key at all is the first entry.
NO_LEASE = (None, True, 1, "", "optional", "WITH", "with ", ["with"], {"with": True})


def _card(holder=None, **facts):
    row = {"name": "dev-01", "state": "running", "vfio": False, **facts}
    cards = machine_cards({"gpu": {"held_by": holder}, "domains": [row]})
    equals("one_card_for_one_domain", len(cards), 1)
    return cards[0]


def _cards(holder, *rows):
    cards = machine_cards({"gpu": {"held_by": holder}, "domains": list(rows)})
    equals("a_card_for_every_domain", sorted(card["name"] for card in cards),
           sorted(row["name"] for row in rows))
    return {card["name"]: card for card in cards}


def _leased_metadata(lease):
    root = ET.fromstring(world.managed_metadata(
        "dev", "vfio", product_machine=True, gpu_handoff_profile="dev"))
    root[0].set("gpu-lease", lease)
    return ET.tostring(root, encoding="unicode")


def test_a_run_without_the_gpu_says_so():
    card = _card(gpu_lease="without")
    equals("running_without_the_gpu", card["gpu"], WITHOUT)
    equals("running_without_relation", card["gpu_relation"], "none")


def test_a_gpu_capable_machine_that_does_not_run_says_it_starts_either_way():
    # The shape a Machine that does not run is defined in is not the shape it
    # last ran: both read the same, and the relation still follows the device.
    for state in NOT_RUNNING:
        name = state.replace(" ", "_")
        for lease, vfio, relation in (("without", False, "none"), ("with", True, "configured")):
            card = _card(state=state, vfio=vfio, gpu_lease=lease)
            equals("%s_%s_starts_either_way" % (name, lease), card["gpu"], EITHER)
            equals("%s_%s_relation" % (name, lease), card["gpu_relation"], relation)
        # Whatever the definition holds beside the word.
        for lease, vfio, relation in (("without", True, "configured"), ("with", False, "none"),
                                      ("with", None, "none")):
            card = _card(state=state, vfio=vfio, gpu_lease=lease)
            equals("%s_%s_device_%s_starts_either_way" % (name, lease, vfio), card["gpu"], EITHER)
            equals("%s_%s_device_%s_relation" % (name, lease, vfio), card["gpu_relation"], relation)


def test_the_holder_and_the_unknown_state_come_before_the_lease():
    held = _card(holder="dev-01", vfio=True, gpu_lease="with")
    equals("running_with_the_gpu_held", held["gpu"], HELD)
    equals("running_with_the_gpu_relation", held["gpu_relation"], "held")
    # The GPU reading is believed before the lease in every state and shape.
    for state in ("running", "unknown", *NOT_RUNNING):
        for lease, vfio in (("with", True), ("without", False)):
            equals("holder_first_%s_%s" % (state.replace(" ", "_"), lease),
                   _card(holder="dev-01", state=state, vfio=vfio, gpu_lease=lease)["gpu"],
                   HELD)
    for lease, vfio in (("with", True), ("without", False), ("without", None)):
        card = _card(state="unknown", vfio=vfio, gpu_lease=lease)
        equals("unknown_state_first_%s_%s" % (lease, vfio), card["gpu"], UNKNOWN)
        equals("unknown_state_relation_%s_%s" % (lease, vfio), card["gpu_relation"], "unknown")
    # Another domain holds it, or the holder reading disagrees.
    equals("running_with_the_gpu_holder_disagrees",
           _card(holder="other", vfio=True, gpu_lease="with")["gpu"], CONFIGURED)
    equals("running_with_the_gpu_no_holder",
           _card(vfio=True, gpu_lease="with")["gpu"], CONFIGURED)


def test_a_run_is_without_the_gpu_only_when_the_host_sees_no_device():
    # The lease word is what was asked; the host device is what is there.
    equals("live_device_beside_without",
           _card(vfio=True, gpu_lease="without")["gpu"], CONFIGURED)
    equals("unread_device_beside_without",
           _card(vfio=None, gpu_lease="without")["gpu"], NONE)
    equals("no_device_beside_with",
           _card(vfio=False, gpu_lease="with")["gpu"], NONE)


def test_another_holder_does_not_change_the_words_of_a_lease():
    # A run without the GPU starts while another Machine holds it, and a
    # Machine that does not run still starts either way once it is free.
    holder = {"name": "win11clean-valley", "state": "running", "vfio": True}
    plain = {"name": "debian-dev", "state": "shut off", "vfio": True}
    for label, state, vfio, lease, words, relation in (
            ("running_without", "running", False, "without", WITHOUT, "none"),
            ("shut_off_without", "shut off", False, "without", EITHER, "none"),
            ("shut_off_with", "shut off", True, "with", EITHER, "configured"),
            ("paused_with", "paused", True, "with", EITHER, "configured"),
            ("crashed_without", "crashed", False, "without", EITHER, "none")):
        cards = _cards("win11clean-valley", holder, plain,
                       {"name": "dev-01", "state": state, "vfio": vfio, "gpu_lease": lease})
        equals("beside_a_holder_%s_words" % label, cards["dev-01"]["gpu"], words)
        equals("beside_a_holder_%s_relation" % label, cards["dev-01"]["gpu_relation"], relation)
        equals("the_holder_beside_%s_words" % label, cards["win11clean-valley"]["gpu"], HELD)
        equals("the_holder_beside_%s_relation" % label,
               cards["win11clean-valley"]["gpu_relation"], "held")
        equals("no_lease_beside_%s_words" % label, cards["debian-dev"]["gpu"], CONFIGURED)
        equals("no_lease_beside_%s_relation" % label,
               cards["debian-dev"]["gpu_relation"], "configured")
    # The holder is itself a Machine with the lease.
    cards = _cards("dev-02",
                   {"name": "dev-02", "state": "running", "vfio": True, "gpu_lease": "with"},
                   {"name": "dev-01", "state": "running", "vfio": False, "gpu_lease": "without"})
    equals("a_lease_holder_words", cards["dev-02"]["gpu"], HELD)
    equals("beside_a_lease_holder_words", cards["dev-01"]["gpu"], WITHOUT)


def test_a_card_without_a_lease_is_the_card_of_before():
    for label, holder, facts, words, relation in (
            ("held", "dev-01", {"vfio": True}, HELD, "held"),
            ("unknown", None, {"state": "unknown", "vfio": None}, UNKNOWN, "unknown"),
            ("configured", None, {"vfio": True}, CONFIGURED, "configured"),
            ("configured_shut_off", None, {"state": "shut off", "vfio": True},
             CONFIGURED, "configured"),
            ("configured_paused", None, {"state": "paused", "vfio": True},
             CONFIGURED, "configured"),
            ("none", None, {"vfio": False}, NONE, "none"),
            ("none_shut_off", None, {"state": "shut off", "vfio": False}, NONE, "none"),
            ("none_crashed", None, {"state": "crashed", "vfio": False}, NONE, "none")):
        plain = _card(holder=holder, **facts)
        equals("no_lease_%s_words" % label, plain["gpu"], words)
        equals("no_lease_%s_relation" % label, plain["gpu_relation"], relation)
        for index, value in enumerate(NO_LEASE):
            equals("no_lease_%s_identical_%d" % (label, index),
                   json.dumps(_card(holder=holder, gpu_lease=value, **facts)),
                   json.dumps(plain))


def test_the_lease_changes_the_words_and_nothing_else():
    facts = {"memory_mb": 8192, "vcpus": 4, "network": "dev", "networks": ["dev"],
             "managed": True, "lifecycle": "permanent", "device_profile": "vfio",
             "trust_profile": "dev", "blocked": None}
    for label, state, vfio, lease, words in (
            ("running_without", "running", False, "without", WITHOUT),
            ("shut_off_without", "shut off", False, "without", EITHER),
            ("shut_off_with", "shut off", True, "with", EITHER),
            ("paused_with", "paused", True, "with", EITHER),
            ("crashed_without", "crashed", False, "without", EITHER)):
        plain = _card(state=state, vfio=vfio, **facts)
        leased = _card(state=state, vfio=vfio, gpu_lease=lease, **facts)
        equals("lease_%s_words" % label, leased["gpu"], words)
        equals("lease_%s_keys" % label, list(leased), list(plain))
        equals("lease_%s_other_facts" % label,
               {key: value for key, value in leased.items() if key != "gpu"},
               {key: value for key, value in plain.items() if key != "gpu"})
        check("lease_%s_is_not_published" % label, "gpu_lease" not in leased)


def test_the_card_reads_the_lease_the_domain_provider_publishes():
    def cards(**domain):
        row = {"name": "dev-01", "memory_mb": 4096, "network": "dev", **domain}
        built = document.build(world.build(domains=[row], trust=None))
        machines = waybar_field(built, "vms")["machines"]
        equals("provider_one_card", [card["name"] for card in machines], ["dev-01"])
        return machines[0]

    without, with_gpu = _leased_metadata("without"), _leased_metadata("with")
    equals("provider_running_without",
           cards(state="running", vfio=False, metadata=without)["gpu"], WITHOUT)
    equals("provider_shut_off_without",
           cards(state="shut off", vfio=False, metadata=without)["gpu"], EITHER)
    equals("provider_shut_off_with",
           cards(state="shut off", vfio=True, metadata=with_gpu)["gpu"], EITHER)
    equals("provider_running_with",
           cards(state="running", vfio=True, metadata=with_gpu)["gpu"], HELD)
    equals("provider_paused_with",
           cards(state="paused", vfio=True, metadata=with_gpu)["gpu"], EITHER)
    equals("provider_crashed_without",
           cards(state="crashed", vfio=False, metadata=without)["gpu"], EITHER)
    # The same domains without the lease's word read as before.
    plain = world.managed_metadata("dev", "vfio", product_machine=True,
                                   gpu_handoff_profile="dev")
    equals("provider_no_lease_running",
           cards(state="running", vfio=False, metadata=plain)["gpu"], NONE)
    equals("provider_no_lease_shut_off",
           cards(state="shut off", vfio=True, metadata=plain)["gpu"], CONFIGURED)
    equals("provider_unknown_lease_word",
           cards(state="shut off", vfio=True, metadata=_leased_metadata("optional"))["gpu"],
           CONFIGURED)


def test_the_provider_cards_of_a_lease_beside_another_holder():
    holder = {"name": "win11clean-valley", "state": "running", "memory_mb": 6144, "vfio": True}
    for label, state, vfio, lease, words in (
            ("running_without", "running", False, "without", WITHOUT),
            ("shut_off_without", "shut off", False, "without", EITHER),
            ("shut_off_with", "shut off", True, "with", EITHER)):
        leased = {"name": "dev-01", "state": state, "memory_mb": 4096, "network": "dev",
                  "vfio": vfio, "metadata": _leased_metadata(lease)}
        built = document.build(world.build(domains=[holder, leased], trust=3))
        equals("provider_holder_beside_%s" % label, built["gpu"]["held_by"], "win11clean-valley")
        cards = {card["name"]: card for card in waybar_field(built, "vms")["machines"]}
        equals("provider_beside_a_holder_%s" % label, cards["dev-01"]["gpu"], words)
        equals("provider_the_holder_beside_%s" % label, cards["win11clean-valley"]["gpu"], HELD)
        equals("provider_the_holder_relation_beside_%s" % label,
               cards["win11clean-valley"]["gpu_relation"], "held")
