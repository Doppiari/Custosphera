import json

from .. import document as doc
from ..events import parse_events
from ..providers.gpu import transaction_facts
from ..render import as_waybar, waybar_field
from .base import Command


class WatchCommand(Command):
    name = "watch"
    help = "stream one JSON line per libvirt event, for a continuous bar module"
    order = 35

    def configure(self, parser):
        from .waybar import FIELDS
        parser.add_argument("--field", choices=FIELDS, default="summary")
        parser.add_argument("--heartbeat", type=positive_seconds, default=60, metavar="SECONDS",
                            help="emit anyway after this long with no event")
        parser.add_argument("--max-cycles", type=int, default=0,
                            help=argparse_suppress())

    def run(self, args, ctx):
        """Blocks on libvirt instead of polling it.

        ``virsh event --timeout N`` returns on an event or after N seconds. The
        Python timeout is deliberately slightly longer: it protects a wedged
        virsh without cutting a 60-second heartbeat down to Runner's ordinary
        15-second command timeout.

        Every line says what woke it: ``wake`` is "start" for the first line,
        "heartbeat" for a timeout and "event" for a libvirt event, and
        ``events`` lists what that same `virsh event` call printed. Lent and
        returned GPU facts need that event and the GPU read on the right side
        of it; two reads that differ are never an event.
        """
        cycles = 0
        wake, events = "start", []
        before = None
        while True:
            before = self._emit(ctx, args.field, wake, events, before)
            cycles += 1
            if args.max_cycles and cycles >= args.max_cycles:
                return 0
            result = ctx.virsh_uncached(
                "event", "--all", "--timeout", str(args.heartbeat),
                timeout=args.heartbeat + 5,
            )
            if result.rc == 0:
                wake, events = "event", parse_events(result.stdout)
                continue
            timed_out = (result.rc == 1 and
                         ("event loop timed out" in result.stdout.lower() or
                          "events received: 0" in result.stdout.lower()))
            if timed_out:
                wake, events = "heartbeat", []
                continue
            return 2

    def _emit(self, ctx, field, wake, events, before):
        """Print one line and return the GPU section it read."""
        ctx.cache.clear()
        document = doc.build(ctx)
        payload = as_waybar(document) if field == "summary" else waybar_field(document, field)
        after = document.get("gpu")
        refused = after.get("refused") if isinstance(after, dict) else None
        if not isinstance(refused, dict):
            refused = {"state": "unknown", "message": "the GPU section could not be read"}
        payload["wake"] = wake
        payload["events"] = events
        payload["gpu_transaction"] = {
            "facts": transaction_facts(events, before, after),
            "refused": refused,
        }
        print(json.dumps(payload), flush=True)
        return after


def positive_seconds(value):
    parsed = int(value)
    if parsed < 1:
        import argparse
        raise argparse.ArgumentTypeError("heartbeat must be at least one second")
    return parsed


def argparse_suppress():
    import argparse
    return argparse.SUPPRESS
