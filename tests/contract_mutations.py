#!/usr/bin/env python3
"""Mutation tests for the non-schema pipeline contract."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Callable

import yaml

import guest_access_close_contract as access
from ci_download_retry_contract import collect_errors as download_errors
from ci_verify_parity_contract import collect_errors as parity_errors
from static_contract import collect_errors
from verify_render_selection_contract import collect_errors as render_selection_errors

ROOT = Path(__file__).resolve().parents[1]
CI = ".github/workflows/ci.yml"
SHELL_CHECK = "sh tools/shell-tests/run.sh"
PALETTE_AND_CHOICES = (
    "python3 tools/palette/audit_palette.py tools/palette/palette.yml",
    "python3 tools/palette/verify_surfaces.py themes",
    "python3 tools/choices/choices.py check",
    "python3 tools/choices/test_choices.py",
    "python3 tools/choices/test_consistency.py",
)


class ContractMutationTests(unittest.TestCase):
    def with_repo(self, mutation: Callable[[Path], None]) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="privatestack-contract-") as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(ROOT, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", ".ansible", "__pycache__"))
            mutation(copy)
            return collect_errors(copy)

    def assert_mutation_fails(self, mutation: Callable[[Path], None], expected: str) -> None:
        errors = self.with_repo(mutation)
        self.assertTrue(errors, "mutation unexpectedly passed")
        self.assertTrue(
            any(expected in error for error in errors),
            f"expected {expected!r}; got:\n" + "\n".join(errors),
        )

    @staticmethod
    def mutate_yaml(root: Path, relative: str, change: Callable[[dict], None]) -> None:
        path = root / relative
        data = yaml.safe_load(path.read_text())
        change(data)
        path.write_text(yaml.safe_dump(data, sort_keys=False))

    def test_baseline_is_green(self) -> None:
        self.assertEqual([], collect_errors(ROOT))

    def assert_obsolete_render_input_rejected(self, relative: str, command: str) -> None:
        def mutation(root: Path) -> None:
            path = root / relative
            source = path.read_text(encoding="utf-8")
            self.assertEqual(source.count(command), 1)
            obsolete = " --extra-vars '{\"hardware_profiles\":{\"nitro-3060\":{\"vfio_ids\":[\"10de:2520\",\"10de:228e\"]}}}'"
            path.write_text(source.replace(command, command + obsolete, 1), encoding="utf-8")

        self.assertEqual(
            [f"{relative} must not pass obsolete hardware_profiles render input"],
            self.with_repo(mutation),
        )

    def test_obsolete_render_input_in_local_terminal_branch(self) -> None:
        self.assert_obsolete_render_input_rejected(
            "verify.sh",
            'if ansible-playbook "${become_args[@]}" -i inventory.ini tests/render.yml "${render_select[@]}"',
        )

    def test_obsolete_render_input_in_local_captured_branch(self) -> None:
        self.assert_obsolete_render_input_rejected(
            "verify.sh",
            'run ansible-playbook "${become_args[@]}" -i inventory.ini tests/render.yml "${render_select[@]}"',
        )

    def test_obsolete_render_input_in_ci(self) -> None:
        self.assert_obsolete_render_input_rejected(
            CI, "ansible-playbook -i inventory.ini tests/render.yml",
        )

    def test_obsolete_render_input_in_review_command(self) -> None:
        self.assert_obsolete_render_input_rejected(
            "docs/independent-review-package.md",
            "ansible-playbook -i inventory.ini tests/render.yml",
        )

    def test_looking_glass_kvmfr_reload_must_stay_runtime_guarded(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/looking_glass/tasks/main.yml"
            source = path.read_text()
            path.write_text(
                source.replace(
                    "when: looking_glass_kvmfr_reload_required | bool\n"
                    "  community.general.modprobe:\n"
                    "    name: kvmfr\n"
                    "    state: absent",
                    "community.general.modprobe:\n"
                    "    name: kvmfr\n"
                    "    state: absent",
                    1,
                )
            )

        self.assert_mutation_fails(
            mutation,
            "kvmfr reload must be explicit and runtime-gated",
        )

    def test_looking_glass_needs_kvm_host(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "group_vars/all/bricks.yml", lambda d: d["brick_requires"].update(looking_glass=["desktop"])),
            "Looking Glass needs desktop and kvm_host",
        )

    def test_unknown_prerequisite_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "group_vars/all/bricks.yml", lambda d: d["brick_requires"].update(looking_glass=["desktop", "kvm_host", "typo"])),
            "looking_glass requires an unknown brick",
        )

    def test_guard_must_reject_unknown_brick_name(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/brick_guard/tasks/main.yml"
            path.write_text(path.read_text().replace("brick_guard_brick in brick_requires", "true"))

        self.assert_mutation_fails(mutation, "brick_guard must reject an unknown brick name")

    def test_vm_contract_must_not_reuse_host_profile(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "schemas/vm-spec.v1.yml"
            path.write_text(path.read_text().replace("device_profile", "host_profile"))

        self.assert_mutation_fails(mutation, "VM specs must use device_profile only")

    def test_unknown_hardware_rescue_must_stay_narrow(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/hardware_probe/tasks/main.yml"
            path.write_text(path.read_text().replace(
                "- name: Leave the evidence needed to add an unknown machine\n      when: host_profile == 'auto'\n",
                "- name: Leave the evidence needed to add an unknown machine\n", 1))

        self.assert_mutation_fails(mutation, "unknown-machine rescue must be limited to automatic selection")

    def test_auto_never_considers_a_profile_without_gpu(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/hardware_probe/filter_plugins/host_profiles.py"
            text = path.read_text()
            skip = '        if "gpu_passthrough" in profile:\n            continue\n'
            self.assertIn(skip, text)
            path.write_text(text.replace(skip, "", 1))

        self.assert_mutation_fails(mutation, "automatic selection must never consider a profile without GPU passthrough")

    def test_probe_must_use_the_rule_it_shares_with_the_installer(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/hardware_probe/tasks/select.yml"
            text = path.read_text()
            shared = "{{ host_profiles | matching_host_profiles(hardware_probe_detected_ids) }}"
            self.assertIn(shared, text)
            path.write_text(text.replace(shared, "{{ ['nitro-3060'] }}", 1))

        self.assert_mutation_fails(mutation, "automatic selection must use the rule it shares with the installer")

    def test_memory_ratio_is_part_of_host_data(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "group_vars/all/hardware.yml", lambda d: d["host_profiles"]["nitro-3060"]["memory"].pop("standard_overcommit_ratio")),
            "nitro-3060 must declare the complete memory budget contract",
        )

    def test_host_memory_policy_is_declared_once(self) -> None:
        """Two margins are valid YAML that a plain loader reads as the last: both orders are refused."""
        margin = "      host_headroom_mb: 3072\n"
        for name, lines in (("nothing kept, then the reviewed margin", "      host_headroom_mb: 0\n" + margin),
                            ("the reviewed margin, then nothing kept", margin + "      host_headroom_mb: 0\n"),
                            ("the reviewed margin twice", margin * 2)):
            with self.subTest(name):
                def mutation(root: Path, lines: str = lines) -> None:
                    path = root / "group_vars/all/hardware.yml"
                    text = path.read_text()
                    # The first margin in the file is Nitro's.
                    self.assertLess(text.index("  nitro-3060:\n"), text.index(margin))
                    self.assertLess(text.index(margin), text.index("  no-gpu-passthrough:\n"))
                    path.write_text(text.replace(margin, lines, 1))
                    reread = yaml.safe_load(path.read_text())["host_profiles"]["nitro-3060"]["memory"]
                    self.assertEqual(reread["host_headroom_mb"], int(lines.split()[-1]))

                self.assert_mutation_fails(mutation, "duplicate mapping key 'host_headroom_mb'")

    def test_reviewed_runtime_identity_cannot_fall_back_to_the_sentinel(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(
                root,
                "host_vars/localhost.yml",
                lambda d: d.update(hyperlab_swtpm_user_declared="__REQUIRED_FROM_HARDWARE__"),
            ),
            "localhost must declare the reviewed Arch libvirt and swtpm identities",
        )

    def test_swtpm_belongs_to_the_kvm_foundation(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(
                root,
                "roles/kvm_host/defaults/main.yml",
                lambda d: d["kvm_host_packages"].remove("swtpm"),
            ),
            "KVM foundation must create the swtpm runtime identity before image_store",
        )

    def test_spice_audio_module_is_a_guest_dependency(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(
                root,
                "group_vars/all/guest.yml",
                lambda d: d["guest_required_packages"].remove("qemu-audio-spice"),
            ),
            "SPICE guests require the complete split QEMU UI, chardev and audio modules",
        )

    def test_spice_audio_needs_a_managed_guest_sound_device(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/guest/templates/domain.xml.j2"
            path.write_text(
                path.read_text().replace(
                    '    <sound model="ich9">\n'
                    '      <codec type="output"/>\n'
                    '      <audio id="1"/>\n'
                    '    </sound>\n',
                    "",
                )
            )

        self.assert_mutation_fails(
            mutation,
            "managed SPICE domains must expose an ICH9 playback-only sound device",
        )

    def test_managed_disk_must_refuse_dac_relabel(self) -> None:
        def mutation(root: Path) -> None:
            path = root / "roles/guest/templates/domain.xml.j2"
            path.write_text(
                path.read_text().replace(
                    '        <seclabel model="dac" relabel="no"/>\n',
                    "",
                )
            )

        self.assert_mutation_fails(
            mutation,
            "managed disks must refuse libvirt DAC relabel of sealed backing chains",
        )


    def test_looking_glass_captured_press_fix_is_guarded(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="privatestack-contract-"
        ) as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(
                ROOT,
                copy,
                symlinks=True,
                ignore=shutil.ignore_patterns(
                    ".git",
                    ".ansible",
                    "__pycache__",
                ),
            )

            path = (
                copy
                / "roles/looking_glass/files/client-captured-button-press.patch"
            )
            source = path.read_text(encoding="utf-8")
            fixed = (
                "if (!core_inputEnabled() || "
                "(!g_cursor.grab && !g_cursor.inView))"
            )
            self.assertIn(fixed, source)
            path.write_text(
                source.replace(
                    fixed,
                    "if (!core_inputEnabled() || !g_cursor.inView)",
                    1,
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "tests/looking_glass_client_input_contract.py",
                ],
                cwd=copy,
                capture_output=True,
                text=True,
                check=False,
            )

            output = result.stdout + result.stderr
            self.assertNotEqual(
                result.returncode,
                0,
                "mutation unexpectedly passed",
            )
            self.assertIn(
                "client input patch SHA-256 differs",
                output,
            )


    def test_runtime_guest_inventory_must_disable_ssh_pseudo_tty(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="privatestack-contract-"
        ) as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(
                ROOT,
                copy,
                symlinks=True,
                ignore=shutil.ignore_patterns(
                    ".git",
                    ".ansible",
                    "__pycache__",
                ),
            )

            path = copy / "playbooks/vm-guest-inventory.yml"
            source = path.read_text(encoding="utf-8")
            marker = "              'ansible_ssh_use_tty=false',\n"
            self.assertIn(marker, source)

            path.write_text(
                source.replace(marker, "", 1),
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "tests/guest_inventory_contract.py",
                ],
                cwd=copy,
                capture_output=True,
                text=True,
                check=False,
            )

            output = result.stdout + result.stderr
            self.assertNotEqual(
                result.returncode,
                0,
                "mutation unexpectedly passed",
            )
            self.assertIn(
                "runtime guest inventory must disable SSH pseudo-TTY allocation",
                output,
            )


class GuestAccessConditionMutationTests(unittest.TestCase):
    """The discovered access contract and these tests share one evaluator."""

    @staticmethod
    def mutate_task(root: Path, group: str, change: Callable[[dict], None]) -> None:
        relative = access.ROLE_TASKS if group == "sudo" else access.PLAYBOOK
        path = root / relative
        data = yaml.safe_load(path.read_text())
        if group == "sudo":
            block = access.named_task(data, "End passwordless sudo once the account has a password")
            task = access.named_task(block["block"], access.SUDO_NAME)
        else:
            play = access.named_task(data, "Prove the agent restriction from the host")
            task = access.named_task(play["tasks"], access.EXEC_NAME if group == "guest-exec" else access.PIN_NAME)
        change(task)
        path.write_text(yaml.safe_dump(data, sort_keys=False))

    def assert_input_rejected(self, change: Callable[[Path], None], expected: str) -> None:
        with tempfile.TemporaryDirectory(prefix="hyperlab-access-input-") as tmp:
            root = Path(tmp)
            for relative in (access.PLAYBOOK, access.ROLE_TASKS):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / relative, target)
            self.assertEqual([], access.collect_condition_errors(root))
            change(root)
            errors = access.collect_condition_errors(root)
            self.assertTrue(any(expected in error for error in errors),
                            f"expected {expected!r}; got {errors}")
        self.assertEqual([], access.collect_condition_errors(ROOT))

    def test_baseline_is_green(self) -> None:
        self.assertEqual([], access.collect_condition_errors(ROOT))

    def test_guest_exec_or_changed_to_and(self) -> None:
        access.check_condition_mutations(ROOT, "or to and")

    def test_guest_exec_constant_false(self) -> None:
        access.check_condition_mutations(ROOT, "constant false")

    def test_guest_exec_omits_stderr(self) -> None:
        access.check_condition_mutations(ROOT, "omitted stderr")

    def test_guest_exec_constant_true(self) -> None:
        access.check_condition_mutations(ROOT, "constant true")

    def test_sudo_comparison_reversed(self) -> None:
        access.check_condition_mutations(ROOT, "reversed sudo")

    def test_pinned_lookup_rc_omitted(self) -> None:
        access.check_condition_mutations(ROOT, "omitted lookup rc")

    def test_missing_or_duplicate_named_task_is_rejected(self) -> None:
        for group in ("guest-exec", "sudo", "pinned key"):
            with self.subTest(group=group, mutation="missing"):
                self.assert_input_rejected(
                    lambda root, group=group: self.mutate_task(root, group, lambda task: task.pop("name")),
                    "expected exactly one named task, got 0",
                )
        for relative, name in ((access.PLAYBOOK, access.EXEC_NAME), (access.ROLE_TASKS, access.SUDO_NAME)):
            def duplicate(root: Path, relative: Path = relative, name: str = name) -> None:
                path = root / relative
                data = yaml.safe_load(path.read_text())
                if relative == access.PLAYBOOK:
                    tasks = data[1]["tasks"]
                else:
                    tasks = access.named_task(data, "End passwordless sudo once the account has a password")["block"]
                tasks.append(dict(access.named_task(tasks, name)))
                path.write_text(yaml.safe_dump(data, sort_keys=False))

            with self.subTest(name=name, mutation="duplicate"):
                self.assert_input_rejected(duplicate, "expected exactly one named task, got 2")

    def test_missing_guard_or_registered_result_is_rejected(self) -> None:
        for group in ("guest-exec", "sudo", "pinned key"):
            for field, expected in (("failed_when", "missing failed_when"), ("register", "registered result changed")):
                with self.subTest(group=group, field=field):
                    self.assert_input_rejected(
                        lambda root, group=group, field=field: self.mutate_task(root, group, lambda task: task.pop(field)), expected,
                    )

    def test_malformed_guard_is_rejected(self) -> None:
        for guard in (None, "", [], {"condition": False}):
            with self.subTest(guard=guard):
                self.assert_input_rejected(
                    lambda root, guard=guard: self.mutate_task(root, "guest-exec", lambda task: task.update(failed_when=guard)),
                    "malformed failed_when",
                )

    def test_evaluation_error_does_not_pass_valid_controls(self) -> None:
        self.assert_input_rejected(
            lambda root: self.mutate_task(root, "pinned key", lambda task: task.update(failed_when="(")),
            "pinned key / matching key: Ansible rejected a valid control",
        )

    def test_missing_unreadable_or_redirected_input_is_rejected(self) -> None:
        for relative in (access.PLAYBOOK, access.ROLE_TASKS):
            with self.subTest(relative=relative, mutation="missing"):
                self.assert_input_rejected(lambda root, relative=relative: (root / relative).unlink(), "condition input rejected")
            with self.subTest(relative=relative, mutation="unreadable"):
                self.assert_input_rejected(lambda root, relative=relative: (root / relative).chmod(0), "readable regular file")
            with self.subTest(relative=relative, mutation="redirected"):
                def redirect(root: Path, relative: Path = relative) -> None:
                    path = root / relative
                    target = path.with_suffix(".original")
                    path.rename(target)
                    path.symlink_to(target.name)

                self.assert_input_rejected(redirect, "must not be redirected")

    def test_duplicate_yaml_guard_is_rejected(self) -> None:
        def duplicate(root: Path) -> None:
            path = root / access.PLAYBOOK
            source = path.read_text()
            marker = "      failed_when: >-\n"
            self.assertEqual(source.count(marker), 2)
            path.write_text(source.replace(marker, "      failed_when: false\n" + marker, 1))

        self.assert_input_rejected(duplicate, "duplicate YAML key 'failed_when'")


class CiVerifyParityMutationTests(unittest.TestCase):
    """Each break edits a copy of ci.yml or verify.sh and must turn the parity contract red."""

    @staticmethod
    def replace_once(path: Path, old: str, new: str) -> None:
        source = path.read_text(encoding="utf-8")
        if source.count(old) != 1:
            raise AssertionError(f"{old!r} occurs {source.count(old)} times in {path.name}, not once")
        path.write_text(source.replace(old, new), encoding="utf-8")

    def assert_parity_fails(self, mutation: Callable[[Path], None], expected: str) -> None:
        with tempfile.TemporaryDirectory(prefix="privatestack-parity-") as tmp:
            copy = Path(tmp)
            (copy / CI).parent.mkdir(parents=True)
            shutil.copy2(ROOT / CI, copy / CI)
            shutil.copy2(ROOT / "verify.sh", copy / "verify.sh")
            mutation(copy)
            errors = parity_errors(copy)
        self.assertTrue(errors, "mutation unexpectedly passed")
        self.assertTrue(
            any(expected in error for error in errors),
            f"expected {expected!r}; got:\n" + "\n".join(errors),
        )

    def test_baseline_is_green(self) -> None:
        self.assertEqual([], parity_errors(ROOT))

    def test_ci_duplicate_yaml_key_is_refused(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        run: 'true'\n        run: {SHELL_CHECK}\n",
            ),
            "duplicate YAML key",
        )

    def test_ci_duplicate_step_id_is_refused(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        id: structural_contracts\n        run: {SHELL_CHECK}\n",
            ),
            "duplicate step id",
        )

    def test_redirected_entrypoints_are_refused(self) -> None:
        for name in (CI, "verify.sh"):
            with self.subTest(name=name):
                def mutation(root: Path, name: str = name) -> None:
                    path = root / name
                    target = path.with_suffix(".original")
                    path.rename(target)
                    path.symlink_to(target.name)

                self.assert_parity_fails(mutation, "entrypoint must be a regular, unredirected file")

    def test_ci_unmodelled_shell_is_refused(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        shell: {{invalid: bash}}\n        run: {SHELL_CHECK}\n",
            ),
            "uses shell",
        )

    def test_ci_shell_step_kept_only_as_its_name_and_a_comment(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        run: |\n          # {SHELL_CHECK}\n          echo '{SHELL_CHECK}'\n",
            ),
            f"CI did not run {SHELL_CHECK}",
        )

    def test_ci_shell_check_behind_an_unreachable_branch(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        run: if false; then {SHELL_CHECK}; fi\n",
            ),
            f"CI did not run {SHELL_CHECK}",
        )

    def test_ci_shell_check_moved_into_the_toolchain_step(self) -> None:
        def mutation(root: Path) -> None:
            self.replace_once(root / CI, f"        run: {SHELL_CHECK}\n", "        run: 'true'\n")
            self.replace_once(
                root / CI,
                "          test -x /usr/lib/qt6/bin/qmlscene\n",
                f"          test -x /usr/lib/qt6/bin/qmlscene\n          {SHELL_CHECK}\n",
            )

        self.assert_parity_fails(mutation, f"CI did not run {SHELL_CHECK}")

    def test_ci_drops_any_palette_or_choices_command(self) -> None:
        for command in PALETTE_AND_CHOICES:
            with self.subTest(command=command):
                self.assert_parity_fails(
                    lambda root, command=command: self.replace_once(
                        root / CI, f"          {command}\n", ""
                    ),
                    f"CI did not run {command}",
                )

    def test_a_required_command_may_not_run_twice(self) -> None:
        command = PALETTE_AND_CHOICES[0]
        for name, prefix, where in ((CI, "          ", "CI"), ("verify.sh", "run ", "verify.sh")):
            with self.subTest(name=name):
                self.assert_parity_fails(
                    lambda root, name=name, prefix=prefix: self.replace_once(
                        root / name, f"{prefix}{command}\n", f"{prefix}{command}\n" * 2
                    ),
                    f"{where} ran {command} 2 times",
                )

    def test_ci_palette_argument_changes(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                "audit_palette.py tools/palette/palette.yml\n",
                "audit_palette.py tools/palette/palette.yaml\n",
            ),
            f"CI did not run {PALETTE_AND_CHOICES[0]}",
        )

    def test_ci_surfaces_argument_changes(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"{PALETTE_AND_CHOICES[1]}\n",
                "python3 tools/palette/verify_surfaces.py roles/host_desktop_sway/files\n",
            ),
            f"CI did not run {PALETTE_AND_CHOICES[1]}",
        )

    def test_matching_wrong_arguments_in_both_paths_are_refused(self) -> None:
        def mutation(root: Path) -> None:
            for name in (CI, "verify.sh"):
                self.replace_once(
                    root / name,
                    "audit_palette.py tools/palette/palette.yml\n",
                    "audit_palette.py tools/palette/palette.yaml\n",
                )

        self.assert_parity_fails(mutation, f"CI did not run {PALETTE_AND_CHOICES[0]}")

    def test_ci_palette_step_may_not_continue_on_error(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                "      - name: Palette and open choices\n",
                "      - name: Palette and open choices\n        continue-on-error: true\n",
            ),
            "sets 'continue-on-error'",
        )

    def test_ci_shell_step_may_not_wait_for_a_manual_event(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                "      - name: Shell structure (no display required)\n",
                "      - name: Shell structure (no display required)\n"
                "        if: github.event_name == 'workflow_dispatch'\n",
            ),
            "sets 'if'",
        )

    def test_ci_must_still_run_on_pull_requests(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(root / CI, "  pull_request:\n", ""),
            "CI must run on every push and every pull request, unfiltered",
        )

    def test_ci_validation_job_may_not_be_optional(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI, "  validate:\n", "  validate:\n    continue-on-error: true\n"
            ),
            "the validate job sets 'continue-on-error'",
        )

    def test_ci_discards_a_failed_child_status(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        run: |\n          {SHELL_CHECK} &\n          wait || true\n",
            ),
            f"CI succeeded while {SHELL_CHECK} failed",
        )

    def test_ci_discarded_status_hides_a_failure(self) -> None:
        command = PALETTE_AND_CHOICES[4]
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI, f"          {command}\n", f"          {command} || true\n"
            ),
            f"CI succeeded while {command} failed",
        )

    def test_ci_pipe_to_tee_hides_a_failure(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / CI,
                f"        run: {SHELL_CHECK}\n",
                f"        run: {SHELL_CHECK} | tee shell-tests.log\n",
            ),
            f"CI succeeded while {SHELL_CHECK} failed",
        )

    def test_ci_later_success_hides_a_failure(self) -> None:
        command = PALETTE_AND_CHOICES[0]

        def mutation(root: Path) -> None:
            self.replace_once(
                root / CI, f"          {command}\n", f"          set +e\n          {command}\n"
            )
            self.replace_once(
                root / CI,
                f"          {PALETTE_AND_CHOICES[4]}\n",
                f"          {PALETTE_AND_CHOICES[4]}\n          echo done\n",
            )

        self.assert_parity_fails(mutation, f"CI succeeded while {command} failed")

    def test_ci_six_checks_after_a_failing_step_are_skipped(self) -> None:
        def mutation(root: Path) -> None:
            source = (root / CI).read_text(encoding="utf-8")
            start = source.index("      # The same commands as verify.sh levels 0f and 0g")
            end = source.index("      - name: Lint every Python file (repo ruleset)\n")
            block = source[start:end]
            self.replace_once(root / CI, block, "")
            self.replace_once(
                root / CI,
                "      - name: Refusal suites (discovered)\n",
                block + "      - name: Refusal suites (discovered)\n",
            )

        self.assert_parity_fails(
            mutation, "when python 'tests/*_contract.py' failed"
        )

    def test_verify_discarded_status_hides_a_failure(self) -> None:
        command = PALETTE_AND_CHOICES[2]
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                f"run {command}\n",
                f"{command} >/dev/null 2>&1 || true\n",
            ),
            f"verify.sh exited 0 while {command} failed",
        )

    def test_verify_drops_the_shell_check(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(root / "verify.sh", f"run {SHELL_CHECK}\n", ""),
            "CI and verify.sh run different tool checks",
        )

    def test_verify_gains_a_check_ci_does_not_run(self) -> None:
        self.assert_parity_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                f"run {PALETTE_AND_CHOICES[4]}\n",
                f"run {PALETTE_AND_CHOICES[4]}\nrun python3 tools/palette/verify_output.py\n",
            ),
            "CI and verify.sh run different tool checks",
        )



class VerifyRenderSelectionMutationTests(unittest.TestCase):
    """Each break edits a copy of verify.sh and must turn the render selection contract red."""

    replace_once = staticmethod(CiVerifyParityMutationTests.replace_once)

    def assert_selection_fails(self, mutation: Callable[[Path], None], expected: str) -> None:
        with tempfile.TemporaryDirectory(prefix="privatestack-render-selection-") as tmp:
            copy = Path(tmp)
            shutil.copy2(ROOT / "verify.sh", copy / "verify.sh")
            mutation(copy)
            errors = render_selection_errors(copy)
        self.assertTrue(errors, "mutation unexpectedly passed")
        self.assertTrue(
            any(expected in error for error in errors),
            f"expected {expected!r}; got:\n" + "\n".join(errors),
        )

    def test_baseline_is_green(self) -> None:
        self.assertEqual([], render_selection_errors(ROOT))

    def test_no_credentials_returns_before_the_render_suite(self) -> None:
        self.assert_selection_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                "        render_select=(--skip-tags privileged)\n        render_judge_missing=1\n",
                "        fail=1\n        return\n",
            ),
            "partial success (pipe): render suite ran [], expected",
        )

    def test_partial_run_must_skip_only_the_privileged_tag(self) -> None:
        self.assert_selection_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                "        render_select=(--skip-tags privileged)\n",
                "        render_select=()\n",
            ),
            "partial success (pipe): render suite ran "
            "['ansible-playbook -i inventory.ini tests/render.yml'], expected "
            "['ansible-playbook -i inventory.ini tests/render.yml --skip-tags privileged']",
        )

    def test_full_runs_may_not_skip_the_judge(self) -> None:
        breaks = (
            (
                "local -a render_select=()\n",
                "local -a render_select=(--skip-tags privileged)\n",
                "full success with a supplied file (pipe): render suite ran",
            ),
            (
                'become_args=(--become-password-file "${PRIVATESTACK_BECOME_PASSWORD_FILE}")\n',
                'become_args=(--become-password-file "${PRIVATESTACK_BECOME_PASSWORD_FILE}")\n'
                "        render_select=(--skip-tags privileged)\n",
                "full success with a supplied file (pipe): render suite ran",
            ),
            (
                "        become_args=()\n",
                "        become_args=()\n        render_select=(--skip-tags privileged)\n",
                "passwordless full success (pipe): render suite ran",
            ),
        )
        for old, new, expected in breaks:
            with self.subTest(new=new):
                self.assert_selection_fails(
                    lambda root, old=old, new=new: self.replace_once(root / "verify.sh", old, new),
                    expected,
                )

    def test_partial_render_failure_may_not_be_swallowed(self) -> None:
        breaks = (
            (
                '        run ansible-playbook "${become_args[@]}"',
                '        ansible-playbook "${become_args[@]}"',
                "partial render failure (pipe): verdict ['VERIFICATION INCOMPLETE",
            ),
            (
                '            echo "   FAIL"\n            fail=1\n',
                '            echo "   FAIL"\n',
                "partial render failure (terminal): verdict ['VERIFICATION INCOMPLETE",
            ),
        )
        for old, new, expected in breaks:
            with self.subTest(old=old):
                self.assert_selection_fails(
                    lambda root, old=old, new=new: self.replace_once(root / "verify.sh", old, new),
                    expected,
                )

    def test_partial_success_may_not_print_all_green(self) -> None:
        self.assert_selection_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                'if [ "${fail}" -eq 0 ] && [ "${render_judge_missing}" -eq 0 ]; then\n',
                'if [ "${fail}" -eq 0 ]; then\n',
            ),
            "partial success (pipe): verdict ['ALL GREEN - ready to commit.']",
        )

    def test_failure_may_not_be_reported_as_the_missing_judge(self) -> None:
        self.assert_selection_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                'elif [ "${fail}" -eq 0 ]; then\n',
                'elif [ "${render_judge_missing}" -eq 1 ]; then\n',
            ),
            "partial run with a lint failure (pipe): verdict ['VERIFICATION INCOMPLETE",
        )

    def test_partial_run_must_name_the_missing_judge(self) -> None:
        self.assert_selection_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                '        echo "   NOT RUN - the privileged nft -c judge of tests/render.yml (no sudo credentials)"\n',
                "        :\n",
            ),
            "partial success (pipe): level 2b reports the nft -c judge as not run 0 times",
        )

    def test_unreadable_supplied_file_may_not_fall_back(self) -> None:
        self.assert_selection_fails(
            lambda root: self.replace_once(
                root / "verify.sh",
                'if [ -n "${PRIVATESTACK_BECOME_PASSWORD_FILE:-}" ]; then\n',
                'if [ -r "${PRIVATESTACK_BECOME_PASSWORD_FILE:-}" ]; then\n',
            ),
            "supplied file missing (pipe): render suite ran "
            "['ansible-playbook -i inventory.ini tests/render.yml --skip-tags privileged",
        )


class CiDownloadRetryMutationTests(unittest.TestCase):
    """Each break edits a copy of ci.yml and must turn the download retry contract red."""

    FONTS = "https://github.com/ryanoasis/nerd-fonts/releases/download/v3.5.1/JetBrainsMono.tar.xz"
    QUICKSHELL = "https://github.com/quickshell-mirror/quickshell/archive/refs/tags/v0.3.2.tar.gz"
    FLAGS = "curl --fail --location --retry 5 --retry-all-errors \\\n            "

    def assert_download_fails(self, old: str, new: str, expected: str) -> None:
        def mutation(root: Path) -> None:
            CiVerifyParityMutationTests.replace_once(root / CI, old, new)

        self.assert_mutation_fails(mutation, expected)

    def assert_mutation_fails(self, mutation: Callable[[Path], None], expected: str) -> None:
        with tempfile.TemporaryDirectory(prefix="privatestack-download-") as tmp:
            copy = Path(tmp)
            (copy / CI).parent.mkdir(parents=True)
            shutil.copy2(ROOT / CI, copy / CI)
            mutation(copy)
            errors = download_errors(copy)
        self.assertTrue(errors, "mutation unexpectedly passed")
        self.assertTrue(
            any(expected in error for error in errors),
            f"expected {expected!r}; got:\n" + "\n".join(errors),
        )

    def test_baseline_is_green(self) -> None:
        self.assertEqual([], download_errors(ROOT))

    def test_fonts_without_retry_all_errors(self) -> None:
        self.assert_download_fails(
            self.FLAGS + self.FONTS,
            self.FLAGS.replace(" --retry-all-errors", "") + self.FONTS,
            "curl lacks --retry-all-errors",
        )

    def test_quickshell_without_retries(self) -> None:
        self.assert_download_fails(
            self.FLAGS + self.QUICKSHELL,
            self.FLAGS.replace("--retry 5", "--retry 0") + self.QUICKSHELL,
            "curl --retry must be at least 1, not '0'",
        )

    def test_download_without_fail(self) -> None:
        self.assert_download_fails(
            self.FLAGS + self.FONTS,
            self.FLAGS.replace("--fail ", "") + self.FONTS,
            "curl lacks --fail",
        )

    def test_download_without_location_keeps_the_redirect_body(self) -> None:
        self.assert_download_fails(
            self.FLAGS + self.QUICKSHELL,
            self.FLAGS.replace("--location ", "") + self.QUICKSHELL,
            "curl exited 0 without exactly the served bytes",
        )

    def test_unmodelled_curl_option(self) -> None:
        self.assert_download_fails(
            self.FLAGS + self.FONTS,
            self.FLAGS.replace("--fail ", "--fail --insecure ") + self.FONTS,
            "curl option '--insecure' is not one this contract models",
        )

    def test_unpinned_download(self) -> None:
        self.assert_download_fails(
            '          echo "946a27e2a276917a03c1079e5c60971af84ece73088c3661dee455d92eb420f7'
            '  ${RUNNER_TEMP}/quickshell.tar.gz" | sha256sum --check\n',
            "",
            "the download is not followed by a SHA-256 check of its output",
        )

    def test_pin_of_another_file(self) -> None:
        self.assert_download_fails(
            '  ${RUNNER_TEMP}/JetBrainsMono.tar.xz" | sha256sum --check\n',
            '  ${RUNNER_TEMP}/quickshell.tar.gz" | sha256sum --check\n',
            "the download is not followed by a SHA-256 check of its output",
        )

    def test_redirected_download(self) -> None:
        self.assert_download_fails(
            '--output "${RUNNER_TEMP}/quickshell.tar.gz"\n',
            '--output "${RUNNER_TEMP}/quickshell.tar.gz" 2>/dev/null\n',
            "a curl line must hold no shell operator, pipe or redirection",
        )

    def test_wrapped_curl(self) -> None:
        self.assert_download_fails(
            self.FLAGS + self.FONTS,
            "command " + self.FLAGS + self.FONTS,
            "curl must be the first and only command on its line",
        )

    def test_wget_download(self) -> None:
        self.assert_download_fails(
            "          fc-cache --force\n",
            "          wget https://example.org/font.tar.xz\n          fc-cache --force\n",
            "wget is not a modelled download",
        )

    def test_workflow_without_downloads(self) -> None:
        def mutation(root: Path) -> None:
            (root / CI).write_text("jobs:\n  validate:\n    steps:\n      - run: 'true'\n", encoding="utf-8")

        self.assert_mutation_fails(mutation, "holds no curl download in the modelled form")

    def test_download_step_without_errexit(self) -> None:
        self.assert_download_fails(
            "        id: toolchain\n",
            "        id: toolchain\n        shell: bash {0}\n",
            "downloads under shell 'bash {0}'; a failed SHA-256 check must stop the step",
        )

    def test_download_step_continues_on_error(self) -> None:
        self.assert_download_fails(
            "        id: toolchain\n",
            "        id: toolchain\n        continue-on-error: true\n",
            "('Install the fixed toolchain') sets 'continue-on-error'",
        )

    def test_download_job_continues_on_error(self) -> None:
        self.assert_download_fails(
            "    runs-on: ubuntu-26.04\n",
            "    runs-on: ubuntu-26.04\n    continue-on-error: true\n",
            "job 'validate' sets 'continue-on-error'",
        )

    def test_download_job_default_shell(self) -> None:
        self.assert_download_fails(
            "    runs-on: ubuntu-26.04\n",
            "    runs-on: ubuntu-26.04\n    defaults:\n      run:\n        shell: bash {0}\n",
            "job 'validate' sets 'defaults'",
        )

    def test_download_step_turns_errexit_off(self) -> None:
        self.assert_download_fails(
            "          sudo apt-get update -qq\n",
            "          set +e\n          sudo apt-get update -qq\n",
            "`set +...` in a download step could turn errexit off",
        )

    def test_download_step_turns_errexit_off_after_operator(self) -> None:
        self.assert_download_fails(
            "          sudo apt-get update -qq\n",
            "          true && set +e\n          sudo apt-get update -qq\n",
            "`set +...` in a download step could turn errexit off",
        )

    def test_download_step_turns_errexit_off_through_builtin(self) -> None:
        self.assert_download_fails(
            "          sudo apt-get update -qq\n",
            "          builtin set +o errexit\n          sudo apt-get update -qq\n",
            "`set +...` in a download step could turn errexit off",
        )

    def test_download_step_defines_a_function(self) -> None:
        self.assert_download_fails(
            "          sudo apt-get update -qq\n",
            "          fetch() { true; }\n          fetch || true\n          sudo apt-get update -qq\n",
            "defines a shell function",
        )

    def test_download_step_defines_a_function_by_keyword(self) -> None:
        self.assert_download_fails(
            "          sudo apt-get update -qq\n",
            "          function fetch { true; }\n          sudo apt-get update -qq\n",
            "defines a shell function",
        )

    ESCAPE = "could run a failed check with errexit ignored"
    # Anchors around the Nerd Fonts download (its pin, `tar`, `fc-cache`)
    # and around the Quickshell download and its pin.
    FONTS_START = "          # Downloads retry any failed answer"
    FONTS_END = "          fc-cache --force\n"
    QUICKSHELL_START = "          " + FLAGS + QUICKSHELL
    QUICKSHELL_END = '  ${RUNNER_TEMP}/quickshell.tar.gz" | sha256sum --check\n'

    def assert_wrapped_fails(self, start: str, before: str, end: str, after: str, expected: str) -> None:
        def mutation(root: Path) -> None:
            path = root / CI
            CiVerifyParityMutationTests.replace_once(path, start, before + start)
            CiVerifyParityMutationTests.replace_once(path, end, end + after)

        self.assert_mutation_fails(mutation, expected)

    def test_download_step_group_ignores_errexit(self) -> None:
        self.assert_wrapped_fails(
            self.FONTS_START, "          {\n", self.FONTS_END, "          } || true\n",
            f"'{{' in a download step {self.ESCAPE}",
        )

    def test_download_step_subshell_ignores_errexit(self) -> None:
        self.assert_wrapped_fails(
            self.FONTS_START, "          (\n", self.FONTS_END, "          ) || true\n",
            f"'(' in a download step {self.ESCAPE}",
        )

    def test_download_step_check_in_condition(self) -> None:
        self.assert_wrapped_fails(
            self.QUICKSHELL_START, "          if\n", self.QUICKSHELL_END, "          then :; fi\n",
            f"'if' in a download step {self.ESCAPE}",
        )

    def test_download_step_check_in_loop_list(self) -> None:
        self.assert_wrapped_fails(
            self.QUICKSHELL_START, "          for attempt in 1; do\n", self.QUICKSHELL_END,
            "          done && true\n",
            f"'for' in a download step {self.ESCAPE}",
        )

    def test_download_step_check_in_command_substitution(self) -> None:
        self.assert_wrapped_fails(
            self.QUICKSHELL_START, "          fetched=$(\n", self.QUICKSHELL_END, "          )\n",
            f"'(' in a download step {self.ESCAPE}",
        )

    def test_download_step_check_in_backticks(self) -> None:
        self.assert_wrapped_fails(
            self.QUICKSHELL_START, "          fetched=`\n", self.QUICKSHELL_END, "          `\n",
            f"'fetched=`' in a download step {self.ESCAPE}",
        )

    def test_download_step_negates_a_command(self) -> None:
        self.assert_download_fails(
            "          fc-cache --force\n",
            "          ! fc-cache --force\n",
            f"'!' in a download step {self.ESCAPE}",
        )

    def test_download_step_or_list(self) -> None:
        self.assert_download_fails(
            "          fc-cache --force\n",
            "          fc-cache --force || true\n",
            f"'||' in a download step {self.ESCAPE}",
        )

    def test_download_step_sets_bash_env(self) -> None:
        self.assert_download_fails(
            "        id: toolchain\n",
            "        id: toolchain\n        env:\n          BASH_ENV: /tmp/errexit-off\n",
            "('Install the fixed toolchain') sets env 'BASH_ENV'",
        )

    def test_download_job_sets_shellopts(self) -> None:
        self.assert_download_fails(
            "    runs-on: ubuntu-26.04\n",
            "    runs-on: ubuntu-26.04\n    env:\n      SHELLOPTS: braceexpand\n",
            "job 'validate' sets env 'SHELLOPTS'",
        )

    def test_download_workflow_sets_env(self) -> None:
        self.assert_download_fails(
            "\njobs:\n",
            "\nenv:\n  ENV: /tmp/errexit-off\n\njobs:\n",
            "the workflow sets env 'ENV'",
        )

    def test_download_step_env_expression(self) -> None:
        self.assert_download_fails(
            "        id: toolchain\n",
            "        id: toolchain\n        env: ${{ fromJSON('{}') }}\n",
            "('Install the fixed toolchain') sets an env that is not a mapping",
        )

    def test_duplicate_yaml_key(self) -> None:
        self.assert_download_fails(
            "        id: toolchain\n",
            "        id: toolchain\n        id: toolchain\n",
            "duplicate YAML key",
        )

    def test_redirected_workflow(self) -> None:
        def mutation(root: Path) -> None:
            path = root / CI
            target = path.with_suffix(".original")
            path.rename(target)
            path.symlink_to(target.name)

        self.assert_mutation_fails(mutation, "must be a regular, unredirected file")


if __name__ == "__main__":
    unittest.main(verbosity=2)
