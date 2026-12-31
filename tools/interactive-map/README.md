# Custosphera Interactive Map preview

Run `python3 -B tools/interactive-map/preview.py` from the repository root.
It reads a snapshot using the installed `hyperlabctl` JSON inventory and
opens it in Qt Quick using `qml6` and PyYAML. When a source is unavailable
the interface says so. Credentials and privileged operations are unnecessary.
The snapshot stays in a private temporary directory and is removed on exit.

Use `--demo` to view the owner-approved fixture, clearly marked as
simulated. The collection follows the design handoff at 840 × 500 and
extends for additional networks. Host management and Internet paths are
separate. No traffic trace is shown in this preview. Network detail lists
the attached Machines, and Machine detail shows the data supplied by the
inventory. Search, zoom, drag, fit, reset, keyboard focus and the list view
are available. Search covers the current inventory from any detail view.
Press Enter to open a single result and Escape to clear the query and return
to the current view.

No page of the shell shows the Map since 2026-12-30. Inside the shell its
network detail can show interface RX and TX rates. The shell derives these from consecutive fresh inventory samples with the
same attached interfaces. A rate is an aggregate for that network. The
standalone snapshot has no live rates, and the Map does not animate routes
without route-specific telemetry.

Run the Qt Quick tests from the root with
`QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software qmltestrunner -input tools/interactive-map/tests`.
The [engineering handoff](../../docs/engineering/design-handoff.md) records
the remaining integration and acceptance gates.
