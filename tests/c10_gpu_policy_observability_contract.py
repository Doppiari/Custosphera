#!/usr/bin/env python3
"""C10 product GPU policy intent versus root-owned observation contract."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(
    0,
    str(ROOT / "tools/hyperlabctl"),
)

sys.path.insert(
    0,
    str(ROOT / "tools/hyperlabctl/tests"),
)

import world
from hyperlabctl import inventory
from hyperlabctl.cli import main as cli_main
from hyperlabctl.domainxml import parse_domain
from hyperlabctl.providers import domains as domains_module
from hyperlabctl.providers.domains import (
    DomainProvider,
    observe_managed_gpu_policies,
)


TRUST = {
    "clean": 3,
    "dev": 2,
    "dirty": 1,
    "lab": 0,
}


def require(
    condition: bool,
    message: str,
) -> None:
    if not condition:
        raise AssertionError(
            message
        )


def domain_row(
    ctx,
) -> tuple[dict, list[dict]]:
    provider = DomainProvider()
    rows = provider.collect(
        ctx
    )

    require(
        len(rows) == 1,
        "product policy test expected exactly one domain",
    )

    return (
        rows[0],
        provider.problems(
            ctx,
            rows,
        ),
    )


def verify_observer_shape() -> None:
    with tempfile.TemporaryDirectory(
        prefix="hyperlab-c10-policy-observer-"
    ) as temporary:
        root = Path(
            temporary
        )

        directory = root / "domains.d"
        directory.mkdir(
            mode=0o755
        )
        directory.chmod(
            0o755
        )

        target = (
            directory
            / "services-workload-01.conf"
        )

        target.write_text(
            "services-workload-01 dev\n",
            encoding="utf-8",
        )
        target.chmod(
            0o644
        )

        policies, state = (
            observe_managed_gpu_policies(
                directory,
                TRUST,
                expected_uid=os.geteuid(),
            )
        )

        require(
            state == "ok"
            and policies
            == {
                "services-workload-01": "dev",
            },
            "valid managed policy was not observed",
        )

        target.write_text(
            "services-workload-01 dirty\n",
            encoding="utf-8",
        )

        policies, state = (
            observe_managed_gpu_policies(
                directory,
                TRUST,
                expected_uid=os.geteuid(),
            )
        )

        require(
            state == "ok"
            and policies[
                "services-workload-01"
            ]
            == "dirty",
            "observer invented requested metadata "
            "instead of reading root policy",
        )

        target.unlink()

        redirected = root / "redirected"
        redirected.write_text(
            "services-workload-01 dev\n",
            encoding="utf-8",
        )

        target.symlink_to(
            redirected
        )

        policies, state = (
            observe_managed_gpu_policies(
                directory,
                TRUST,
                expected_uid=os.geteuid(),
            )
        )

        require(
            policies == {}
            and state == "unsafe",
            "redirected managed policy was trusted",
        )


def verify_domain_telemetry() -> None:
    with tempfile.TemporaryDirectory(
        prefix="hyperlab-c10-policy-domain-"
    ) as temporary:
        root = Path(
            temporary
        )

        directory = root / "domains.d"
        directory.mkdir(
            mode=0o755
        )
        directory.chmod(
            0o755
        )

        target = (
            directory
            / "services-workload-01.conf"
        )

        target.write_text(
            "services-workload-01 dev\n",
            encoding="utf-8",
        )
        target.chmod(
            0o644
        )

        ctx = world.build(
            domains=[
                {
                    "name": "services-workload-01",
                    "state": "running",
                    "memory_mb": 1024,
                    "vfio": True,
                    "network": "services",
                    "metadata": world.managed_metadata(
                        "services",
                        "vfio",
                        product_machine=True,
                        gpu_handoff_profile="dev",
                        image_sha256="a" * 64,
                    ),
                }
            ]
        )

        ctx.config.gpu_handoff_managed_dir = str(
            directory
        )

        original = (
            domains_module.observe_managed_gpu_policies
        )

        def observe_as_test_user(
            observed_directory,
            trust_levels,
            *,
            expected_uid=None,
        ):
            # The provider names the owner it expects; this fixture's
            # policy belongs to the test user, so that owner is forced.
            del expected_uid
            return original(
                observed_directory,
                trust_levels,
                expected_uid=os.geteuid(),
            )

        domains_module.observe_managed_gpu_policies = (
            observe_as_test_user
        )

        try:
            row, problems = domain_row(
                ctx
            )

            require(
                row["gpu_handoff_profile"]
                == "dev",
                "requested GPU handoff metadata was lost",
            )

            require(
                row["gpu_trust_profile"]
                == "dev"
                and row["gpu_policy_state"]
                == "verified",
                "verified root policy was not published",
            )

            require(
                not any(
                    problem["id"]
                    == "domains.gpu_policy_unverified"
                    for problem in problems
                ),
                "verified root policy was reported unverified",
            )

            target.unlink()

            row, problems = domain_row(
                ctx
            )

            require(
                row["gpu_handoff_profile"]
                == "dev"
                and row["gpu_trust_profile"]
                is None
                and row["gpu_policy_state"]
                == "missing",
                "missing root policy was replaced "
                "with metadata intent",
            )

            require(
                any(
                    problem["id"]
                    == "domains.gpu_policy_unverified"
                    for problem in problems
                ),
                "missing root policy was not diagnosed",
            )

            target.write_text(
                "services-workload-01 dirty\n",
                encoding="utf-8",
            )
            target.chmod(
                0o644
            )

            row, problems = domain_row(
                ctx
            )

            require(
                row["gpu_handoff_profile"]
                == "dev"
                and row["gpu_trust_profile"]
                == "dirty"
                and row["gpu_policy_state"]
                == "mismatch",
                "root policy mismatch was hidden",
            )

            require(
                any(
                    problem["id"]
                    == "domains.gpu_policy_unverified"
                    for problem in problems
                ),
                "root policy mismatch was not diagnosed",
            )

        finally:
            domains_module.observe_managed_gpu_policies = (
                original
            )


MACHINE = "development-01"


def machine_metadata(
    lease: str | None,
    *,
    device: str = "vfio",
    handoff: str | None = "dev",
) -> str:
    """Product Machine metadata, with the gpu-lease attribute when one is given."""
    root = ET.fromstring(
        world.managed_metadata(
            "dev",
            device,
            product_machine=True,
            gpu_handoff_profile=handoff,
            image_sha256="a" * 64,
        )
    )

    if lease is not None:
        root[0].set(
            "gpu-lease",
            lease,
        )

    return ET.tostring(
        root,
        encoding="unicode",
    )


def machine_host(
    lease: str | None,
    *,
    hostdev: bool = False,
    policy: str | None = "dev",
    device: str = "vfio",
    handoff: str | None = "dev",
):
    """A fake host with one product Machine and its root-owned policy."""
    return world.build(
        domains=[
            {
                "name": MACHINE,
                "state": "shut off",
                "memory_mb": 1024,
                "vfio": hostdev,
                "network": "dev",
                "metadata": machine_metadata(
                    lease,
                    device=device,
                    handoff=handoff,
                ),
            }
        ],
        installed_managed=(
            {}
            if policy is None
            else {MACHINE: policy}
        ),
    )


def listed_rows(
    ctx,
) -> list[dict]:
    """What `hyperlabctl --json vm list` prints for this host."""
    buffer = io.StringIO()

    with redirect_stdout(buffer):
        code = cli_main(
            ["vm", "list", "--json"],
            ctx=ctx,
        )

    require(
        code == 0,
        "vm list --json failed on the fake host",
    )

    return json.loads(
        buffer.getvalue()
    )


def verify_lease_reading() -> None:
    for lease, hostdev, expected in (
        ("without", False, "without"),
        ("with", True, "with"),
        (None, True, None),
        (None, False, None),
        ("optional", True, None),
        ("", False, None),
        ("WITHOUT", False, None),
        (" without", False, None),
    ):
        ctx = machine_host(
            lease,
            hostdev=hostdev,
        )

        parsed = parse_domain(
            ctx.virsh("dumpxml", MACHINE).stdout
        )

        require(
            "gpu_lease" in parsed
            and parsed["gpu_lease"] == expected
            and parsed["vfio"] is hostdev,
            f"gpu-lease {lease!r} parsed to "
            f"{parsed.get('gpu_lease')!r} with vfio {parsed['vfio']!r}",
        )

        observed = inventory.domains(ctx)[0]

        require(
            observed["gpu_lease"] == expected,
            f"the inventory lost gpu-lease {lease!r}",
        )

        rows = listed_rows(
            machine_host(
                lease,
                hostdev=hostdev,
            )
        )

        require(
            len(rows) == 1
            and "gpu_lease" in rows[0]
            and rows[0]["gpu_lease"] == expected
            and rows[0]["vfio"] is hostdev,
            f"vm list --json does not carry gpu-lease {lease!r}: "
            f"{rows[0].get('gpu_lease', 'no key')!r}",
        )

    # A document without managed metadata has no lease to read.
    bare = world.build(
        domains=[
            {
                "name": MACHINE,
                "state": "shut off",
                "memory_mb": 1024,
            }
        ]
    )

    require(
        parse_domain(
            bare.virsh("dumpxml", MACHINE).stdout
        )["gpu_lease"]
        is None,
        "an unmanaged domain was given a GPU lease",
    )

    # An unreadable domain says nothing about its lease, in the inventory
    # and in the rows the shell reads.
    for rows_of in (
        inventory.domains,
        listed_rows,
    ):
        unreadable = machine_host("without")
        unreadable.runner.register(
            world.VIRSH + ["dumpxml", MACHINE],
            (1, "", "error: failed to get domain"),
        )

        rows = rows_of(unreadable)

        require(
            len(rows) == 1
            and rows[0]["state"] == "unknown"
            and "gpu_lease" in rows[0]
            and rows[0]["gpu_lease"] is None,
            "an unreadable domain does not carry gpu_lease: None "
            f"({rows_of.__name__})",
        )


def problem_ids(
    problems: list[dict],
) -> set[str]:
    return {
        problem["id"]
        for problem in problems
        if problem["id"].startswith("domains.gpu_policy_")
    }


def verify_machine_without_the_gpu() -> None:
    """A leased Machine defined without the GPU answers to its policy."""
    for label, host, state, observed, expected_problems in (
        (
            "a matching policy",
            machine_host("without"),
            "verified",
            "dev",
            set(),
        ),
        (
            "no policy",
            machine_host("without", policy=None),
            "missing",
            None,
            {"domains.gpu_policy_unverified"},
        ),
        (
            "another policy",
            machine_host("without", policy="dirty"),
            "mismatch",
            "dirty",
            {"domains.gpu_policy_unverified"},
        ),
        (
            "no requested profile",
            machine_host("without", handoff=None),
            "metadata-missing",
            "dev",
            {"domains.gpu_policy_unverified"},
        ),
        # The same Machine with the GPU, for comparison: nothing differs.
        (
            "the GPU and a matching policy",
            machine_host("with", hostdev=True),
            "verified",
            "dev",
            set(),
        ),
        (
            "the GPU and no policy",
            machine_host("with", hostdev=True, policy=None),
            "missing",
            None,
            {"domains.gpu_policy_unverified"},
        ),
        # Without the lease's own word a policy is still a leftover.
        (
            "no lease and a policy",
            machine_host(None),
            "unexpected",
            "dev",
            {"domains.gpu_policy_unexpected"},
        ),
        (
            "no lease and no policy",
            machine_host(None, policy=None),
            "not-required",
            None,
            set(),
        ),
        (
            "a lease said to hold the GPU and no host device",
            machine_host("with"),
            "unexpected",
            "dev",
            {"domains.gpu_policy_unexpected"},
        ),
        (
            "an unknown lease word",
            machine_host("optional"),
            "unexpected",
            "dev",
            {"domains.gpu_policy_unexpected"},
        ),
        (
            "the standard profile and the lease's word",
            machine_host("without", device="standard", handoff=None),
            "unexpected",
            "dev",
            {"domains.gpu_policy_unexpected"},
        ),
        (
            "the standard profile, the lease's word and no policy",
            machine_host(
                "without",
                device="standard",
                handoff=None,
                policy=None,
            ),
            "not-required",
            None,
            set(),
        ),
    ):
        row, problems = domain_row(
            host
        )

        require(
            row["gpu_policy_state"] == state
            and row["gpu_trust_profile"] == observed,
            f"a Machine with {label} reads "
            f"{row['gpu_policy_state']!r} / {row['gpu_trust_profile']!r}, "
            f"not {state!r} / {observed!r}",
        )

        require(
            problem_ids(problems) == expected_problems,
            f"a Machine with {label} raised "
            f"{sorted(problem_ids(problems))}, "
            f"not {sorted(expected_problems)}",
        )

    # The exception never hides a host device: a Machine that says
    # "without" and holds one is read as a holder.
    row, problems = domain_row(
        machine_host("without", hostdev=True, policy=None)
    )

    require(
        row["vfio"] is True
        and row["gpu_lease"] == "without"
        and row["gpu_policy_state"] == "missing"
        and problem_ids(problems)
        == {"domains.gpu_policy_unverified"},
        "a Machine that says 'without' and holds a host device "
        "was not held to its policy",
    )

    # An unusable policy surface is reported for a run without the GPU as
    # it is for a run with it.
    for hostdev, lease in (
        (False, "without"),
        (True, "with"),
    ):
        host = machine_host(
            lease,
            hostdev=hostdev,
        )
        Path(host.config.gpu_handoff_managed_dir).chmod(0o777)

        row, problems = domain_row(
            host
        )

        require(
            row["gpu_policy_state"] == "unsafe"
            and row["gpu_trust_profile"] is None
            and problem_ids(problems)
            == {"domains.gpu_policy_unverified"},
            f"a writable policy directory reads "
            f"{row['gpu_policy_state']!r} for a Machine {lease} the GPU",
        )


def main() -> int:
    verify_observer_shape()
    verify_domain_telemetry()
    verify_lease_reading()
    verify_machine_without_the_gpu()

    print(
        "C10 root GPU policy observability contract: OK"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(
        main()
    )
