"""Where the GPU sits on the trust ladder inside this boot.

The hook writes one number to /run/gpu-handoff/trust. No file means the GPU was
never claimed since boot, which is the only state from which anything can rise.

The hook sees only prepares. `ladder_state` says whether that record still
describes the GPU: "recorded" when every live domain was read and each one that
holds a passthrough device is in the installed GPU policy at exactly the
recorded rung, "outside-policy" when a holder is not (only a reboot resets the
GPU then), "unverified" when that could not be read. The holders are observed
whether or not the record itself is readable.
"""

from ..errors import HyperlabError, Missing, Unavailable
from .base import Provider
from .domains import observe_pci_holders


UNMAPPED = ("holds a PCI passthrough device but is in neither the installed static GPU "
            "policy nor domains.d")
NEVER_RECORDED = "holds the GPU at a rung the hook never recorded for it"


def _rank_mapped_holders(holders, levels, recorded, readable):
    """Compare each holder the policy maps with the rung that was read.

    A prepare with passthrough writes exactly the holder's own level, and the
    managed start refuses a second GPU start while it runs. Any other rung,
    higher or lower, or none at all, is not the one the hook wrote for this
    use. `recorded` is None when nothing was claimed since boot. When the
    rung is not `readable` the holder is unknown, and so is one whose profile
    has no level.
    """
    outside = list(holders["outside_policy"])
    unverified = list(holders["unverified"])
    reasons = dict(holders["reasons"])
    outside_reasons = {}
    for name, profile in holders["mapped_holders"].items():
        level = levels.get(profile)
        if level is None:
            unverified.append(name)
            reasons[name] = "its GPU profile %s has no level in gpu_trust_levels" % profile
        elif not readable:
            unverified.append(name)
            reasons[name] = "it is in the policy, but the recorded rung could not be read"
        elif recorded != level:
            outside.append(name)
            outside_reasons[name] = NEVER_RECORDED
    if outside:
        state = "outside-policy"
    elif unverified:
        state = "unverified"
    else:
        # The scan's own answer: "unverified" when it could list no domain.
        state = holders["state"]
    return {"ladder_state": state, "outside_policy": outside,
            "outside_reasons": outside_reasons, "unverified": unverified,
            "unverified_reasons": reasons}


def _read_rung(ctx, levels):
    try:
        raw = ctx.read_text(ctx.config.gpu_handoff_state).strip()
    except Missing:
        # Only genuine absence means "never claimed since boot".
        return {"level": None, "name": None, "claimed": False, "can_ascend": True,
                "ladder": levels}
    try:
        level = int(raw)
    except ValueError as exc:
        raise Unavailable("trust state %r is not a number" % raw) from exc
    name = next((key for key, value in levels.items() if value == level), None)
    return {"level": level, "name": name, "claimed": True, "can_ascend": False,
            "ladder": levels}


class TrustProvider(Provider):
    key = "trust"
    order = 20
    summary = "current GPU trust level and whether it can still rise"

    def collect(self, ctx):
        levels = ctx.config.var("gpu_trust_levels", {}) or {}
        # Holders first: a prepare writes its rung before its domain runs, so
        # a holder seen here has the rung read next.
        holders = observe_pci_holders(ctx)
        try:
            section = _read_rung(ctx, levels)
            readable = True
        except HyperlabError as exc:
            # A permission or I/O failure, or a nonnumeric record, leaves the
            # section null: every renderer reports the claim as unknown
            # instead of affirming "unclaimed". A holder is the exception:
            # one confirmed outside must still be named and still read "reboot
            # to reset", and a mapped one must be named as unknown. The
            # section then survives without a rung and keeps the read failure
            # as its own problem.
            if not holders["outside_policy"] and not holders["mapped_holders"]:
                raise
            section = {"level": None, "name": None, "claimed": None, "can_ascend": False,
                       "ladder": levels,
                       "rung_error": {"id": exc.problem_id, "severity": exc.severity,
                                      "message": str(exc)}}
            readable = False
        section.update(_rank_mapped_holders(holders, levels, section["level"], readable))
        if section["ladder_state"] != "recorded":
            section["can_ascend"] = False
        return section

    def problems(self, ctx, section):
        found = []
        if not section:
            return found
        if section.get("rung_error"):
            found.append(dict(section["rung_error"]))
        if section.get("claimed") and section.get("name") is None:
            found.append({
                "id": "trust.level_unmapped",
                "severity": "error",
                "message": "trust level %s matches no entry in gpu_trust_levels"
                           % section["level"],
            })
        outside_reasons = section.get("outside_reasons") or {}
        for name in section.get("outside_policy") or []:
            found.append({
                "id": "trust.gpu_outside_policy",
                "severity": "error",
                "message": "%s %s: the recorded rung no longer describes the GPU; GPU "
                           "state unknown, reboot to reset"
                           % (name, outside_reasons.get(name, UNMAPPED)),
            })
        reasons = section.get("unverified_reasons") or {}
        for name in section.get("unverified") or []:
            found.append({
                "id": "trust.gpu_holders_unverified",
                "severity": "error",
                "message": "whether %s holds a passthrough device outside the GPU "
                           "policy is unknown: %s"
                           % (name, reasons.get(name, "it could not be read")),
            })
        if section.get("ladder_state") == "unverified" and not section.get("unverified"):
            found.append({
                "id": "trust.gpu_holders_unverified",
                "severity": "error",
                "message": "the libvirt domain list could not be read: whether a domain "
                           "outside the GPU policy holds a passthrough device is unknown",
            })
        return found
