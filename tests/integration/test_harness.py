"""Host-only checks for isolation, firmware selection and honest reporting."""

import base64
import io
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


from integration import add_test_policy, guest, run as harness


class HarnessTests(unittest.TestCase):
    def args(self, *arguments):
        return harness.parser().parse_args(arguments)

    def test_setup_retries_bad_key_and_never_sends_it_to_additional_account(self):
        key = "-".join(["ABC234"] * 8)
        with (
            mock.patch.object(guest, "role", return_value="payload"),
            mock.patch.object(Path, "exists", return_value=False),
            mock.patch.object(
                guest,
                "account_helper",
                side_effect=[
                    {"event": "unlock-error"},
                    {"firstboot": True},
                    {"firstboot": False},
                ],
            ) as helper,
        ):
            guest.create_accounts("fixture password", recovery_key=key)
        wrong, retry, additional = helper.call_args_list
        self.assertEqual(wrong.args[0], "mertensia-setup")
        self.assertNotEqual(wrong.args[1]["recovery_key"], key)
        self.assertEqual(
            retry.args, (wrong.args[0], dict(wrong.args[1], recovery_key=key))
        )
        self.assertEqual(additional.args[0], guest.ACCOUNT)
        self.assertNotIn("recovery_key", additional.args[1])

    def test_sealed_recovery_can_finish_after_the_old_health_deadline(self):
        with (
            mock.patch.object(guest, "role", return_value="payload"),
            mock.patch.object(guest, "sealed_boot", return_value=True),
            mock.patch.object(guest.time, "monotonic", side_effect=[0, 1, 241]),
            mock.patch.object(guest.time, "sleep"),
            mock.patch.object(
                guest,
                "run",
                side_effect=[
                    "ActiveState=activating",
                    "ActiveState=active\nResult=success",
                    "rollback complete",
                ],
            ),
            mock.patch.object(
                guest, "boot_identity", return_value={"digest": "original"}
            ),
            mock.patch.object(Path, "read_text", return_value="boot-id"),
        ):
            result = guest.boot_health()
        self.assertTrue(result["healthy"])
        self.assertEqual(result["digest"], "original")

    def test_management_denial_requires_the_specific_helper_error(self):
        request = {
            "username": guest.ROTATION_ACCOUNT,
            "operation": "set-admin",
            "enabled": True,
        }
        reason = "not an administrator"
        with (
            mock.patch.object(
                guest.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1002)
            ),
            mock.patch.object(guest.subprocess, "run") as invoke,
        ):
            invoke.return_value = SimpleNamespace(
                returncode=1, stdout=json.dumps({"ok": False, "message": reason})
            )
            guest.account_helper(guest.SECOND_ACCOUNT, request, expect_denial=reason)
            self.assertEqual(invoke.call_args.kwargs["env"]["PKEXEC_UID"], "1002")
            for code, reply in [
                (0, {"ok": True, "username": guest.ROTATION_ACCOUNT}),
                (1, {"ok": False, "message": "unrelated failure"}),
                (0, {"ok": False, "message": reason}),
            ]:
                invoke.return_value = SimpleNamespace(
                    returncode=code, stdout=json.dumps(reply)
                )
                with self.assertRaisesRegex(
                    RuntimeError, "expected account helper denial"
                ):
                    guest.account_helper(
                        guest.SECOND_ACCOUNT, request, expect_denial=reason
                    )

    def test_role_change_losing_unrelated_group_stops_before_removal(self):
        with (
            mock.patch.object(guest, "wait_for_inactive_home"),
            mock.patch.object(Path, "is_file", return_value=True),
            mock.patch.object(guest, "account_helper") as helper,
            mock.patch.object(guest, "run", return_value='{"memberOf":["wheel"]}'),
            self.assertRaisesRegex(RuntimeError, "lost a group"),
        ):
            guest.account_management_checks()
        self.assertEqual(helper.call_args.args[1]["operation"], "set-admin")
        self.assertFalse(
            any(c.args[1]["operation"] == "remove" for c in helper.call_args_list)
        )

    def test_password_rotation_uses_a_disposable_account_and_checks_both_credentials(
        self,
    ):
        original = "fixture-password"
        steps = mock.Mock()
        with (
            mock.patch.object(guest, "account_request") as create,
            mock.patch.object(guest, "pam_authenticate") as authenticate,
            mock.patch.object(guest, "wait_for_inactive_home") as wait,
            mock.patch.object(
                guest.subprocess, "run", return_value=SimpleNamespace(returncode=0)
            ) as change,
        ):
            steps.attach_mock(authenticate, "authenticate")
            steps.attach_mock(wait, "wait")
            steps.attach_mock(change, "change")
            guest.password_change_checks(original)

        change.assert_called_once()
        request = json.loads(change.call_args.kwargs["input"])
        username = request["username"]
        self.assertNotIn(username, (guest.ACCOUNT, guest.SECOND_ACCOUNT))
        self.assertEqual(change.call_args.args[0][:3], ["runuser", "--user", username])
        self.assertEqual(request["current"], original)
        self.assertNotEqual(request["new"], original)
        create.assert_called_once_with(username, original, firstboot=False)
        self.assertEqual(
            steps.mock_calls,
            [
                mock.call.authenticate(username, original),
                mock.call.wait(username),
                mock.call.change(*change.call_args.args, **change.call_args.kwargs),
                mock.call.authenticate(username, original, expect_success=False),
                mock.call.authenticate(username, request["new"]),
            ],
        )

    def test_rotation_waits_through_homed_deactivation(self):
        with (
            mock.patch("dbus.SystemBus"),
            mock.patch("dbus.Interface") as interface,
            mock.patch.object(guest.time, "sleep") as sleep,
        ):
            lookup = interface.return_value.GetHomeByName
            lookup.side_effect = [
                (1000, state) for state in ("active", "deactivating", "inactive")
            ]
            guest.wait_for_inactive_home("rotation")
        self.assertEqual(lookup.call_args_list, [mock.call("rotation", timeout=10)] * 3)
        self.assertEqual(sleep.call_count, 2)

    def test_stuck_home_stops_before_password_change(self):
        with (
            mock.patch.object(guest, "account_request"),
            mock.patch.object(guest, "pam_authenticate"),
            mock.patch("dbus.SystemBus"),
            mock.patch("dbus.Interface") as interface,
            mock.patch.object(guest.time, "monotonic", side_effect=[0, 1, 61]),
            mock.patch.object(guest.time, "sleep"),
            mock.patch.object(guest.subprocess, "run") as change,
            self.assertRaisesRegex(RuntimeError, "did not become inactive"),
        ):
            interface.return_value.GetHomeByName.return_value = (1000, "deactivating")
            guest.password_change_checks("private-fixture-value")
        change.assert_not_called()

    def test_rotation_failure_reports_only_a_fixed_category(self):
        import dbus
        from mertensia.accounts import client, passwords

        secret = "private-fixture-value"
        busy = dbus.DBusException(secret, name="org.freedesktop.home1.HomeBusy")
        pam = client.RequestError(secret)
        pam.__cause__ = passwords.PamError(20)

        def run_child(argv, **kwargs):
            self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            with (
                mock.patch.object(sys, "path", list(sys.path)),
                mock.patch.object(sys, "stdin", io.StringIO(kwargs["input"])),
                self.assertRaises(SystemExit) as result,
            ):
                exec(argv[-1], {})
            return SimpleNamespace(returncode=result.exception.code)

        for error, category in (
            (busy, "busy home"),
            (dbus.DBusException(secret), "D-Bus request failed"),
            (pam, "PAM password change failed"),
            (client.RequestError(secret), "account request rejected"),
            (ValueError(secret), "unexpected client error"),
        ):
            with (
                self.subTest(category=category),
                mock.patch.object(guest, "account_request"),
                mock.patch.object(guest, "pam_authenticate"),
                mock.patch.object(guest, "wait_for_inactive_home"),
                mock.patch.object(guest.subprocess, "run", side_effect=run_child),
                mock.patch.object(client, "AccountsClient") as accounts,
                self.assertRaisesRegex(RuntimeError, category) as failure,
            ):
                accounts.return_value.change_password.side_effect = error
                guest.password_change_checks(secret)
            self.assertNotIn(secret, str(failure.exception))
            accounts.return_value.change_password.assert_called_once()

    def test_persisted_agent_has_its_own_local_enablement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_unit = Path(__file__).with_name("mertensia-integration.service")
            vendor_units = root / "usr/lib/systemd/system"
            local_units = root / "etc/systemd/system"
            vendor_units.mkdir(parents=True)
            local_units.mkdir(parents=True)
            (vendor_units / fixture_unit.name).write_bytes(fixture_unit.read_bytes())
            browser_unit = fixture_unit.with_name("mertensia-integration-brave.service")
            (vendor_units / browser_unit.name).write_bytes(browser_unit.read_bytes())

            def systemctl(args, **kwargs):
                if "--now" not in args:
                    subprocess.run(
                        ["systemctl", "--root", str(root), *args[1:]],
                        check=True,
                        capture_output=True,
                    )

            systemctl(["systemctl", "enable", fixture_unit.name])
            state = root / "var/lib/mertensia-integration"
            state.parent.mkdir(parents=True)
            role_file = root / "role"
            role_file.write_text("payload\n")
            paths = {
                "/usr/lib/systemd/system": vendor_units,
                "/etc/systemd/system": local_units,
            }
            paths["/usr/share/mertensia-integration/brave_probe.py"] = (
                fixture_unit.with_name("brave_probe.py")
            )
            with (
                mock.patch.object(
                    guest,
                    "Path",
                    side_effect=lambda value: paths.get(value, Path(value)),
                ),
                mock.patch.object(guest, "TEST_STATE", state),
                mock.patch.object(guest, "ROLE", role_file),
                mock.patch.object(guest, "run", side_effect=systemctl),
            ):
                guest.persist_agent()

            wants = local_units / "multi-user.target.wants"
            unit = local_units / "mertensia-integration-persisted.service"
            self.assertFalse((wants / fixture_unit.name).is_symlink())
            self.assertIn(str(state / "agent.py"), unit.read_text())
            self.assertEqual(
                (wants / unit.name).readlink(), Path("/etc/systemd/system") / unit.name
            )
            browser_path = state / "brave_probe.py"
            self.assertTrue(browser_path.is_file())
            self.assertIn(
                str(browser_path), (local_units / browser_unit.name).read_text()
            )

    def test_automatic_update_requires_a_tag_in_the_trusted_fixture_repository(self):
        image = "ghcr.io/example/mertensia-integration"
        for arguments in (
            ["--automatic-update-image", image + ":next"],
            [
                "--upgrade-image",
                image + ":next",
                "--automatic-update-image",
                image + "@sha256:" + "a" * 64,
            ],
            [
                "--upgrade-image",
                image + ":next",
                "--automatic-update-image",
                "ghcr.io/example/other-integration:next",
            ],
        ):
            with (
                self.subTest(arguments=arguments),
                self.assertRaises(SystemExit) as raised,
            ):
                harness.main(arguments)
            self.assertEqual(raised.exception.code, 2)

    def test_automatic_update_restores_test_origin_when_staging_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            deployment_root = root / "deployments"
            origin = deployment_root / "default/deploy/abcd.0.origin"
            origin.parent.mkdir(parents=True)
            original = "[origin]\ncontainer-image-reference=ostree-unverified-registry:localhost/test:base\n"
            origin.write_text(original)
            policy = root / "policy.json"
            repository = "ghcr.io/example/mertensia-integration"
            policy.write_text(
                json.dumps(
                    {
                        "transports": {
                            "docker": {repository: [{"type": "sigstoreSigned"}]}
                        }
                    }
                )
            )
            boot_id = root / "boot-id"
            boot_id.write_text("boot-a")
            actual_path = Path

            def path(value):
                return {
                    "/sysroot/ostree/deploy": deployment_root,
                    "/etc/containers/mertensia-bootc-policy.json": policy,
                    "/proc/sys/kernel/random/boot_id": boot_id,
                }.get(str(value), actual_path(value))

            mount_mode = "ro"
            open_path = Path.open

            def open_with_mount(path, mode="r", *args, **kwargs):
                if path == origin and mode.startswith("w") and mount_mode == "ro":
                    raise OSError(30, "Read-only file system", str(path))
                return open_path(path, mode, *args, **kwargs)

            def run(args, **kwargs):
                nonlocal mount_mode
                if args[0] == "findmnt":
                    self.assertEqual(args[-1], "/sysroot")
                    return mount_mode + ",relatime"
                if args[0] == "mount":
                    self.assertEqual(args[-1], "/sysroot")
                    remount, bind, mount_mode = args[2].split(",")
                    self.assertEqual((remount, bind), ("remount", "bind"))
                    self.assertIn(mount_mode, {"ro", "rw"})
                if args[-1] == "bootc-fetch-apply-updates.service":
                    self.assertEqual(mount_mode, "ro")
                    self.assertIn(
                        "ostree-image-signed:docker://" + repository + ":next",
                        origin.read_text(),
                    )
                    raise RuntimeError("download failed")
                return ""

            identity = {
                "digest": "original",
                "status": {
                    "status": {
                        "booted": {
                            "ostree": {
                                "stateroot": "default",
                                "checksum": "abcd",
                                "deploySerial": 0,
                            }
                        }
                    }
                },
            }
            with (
                mock.patch.object(guest, "Path", side_effect=path),
                mock.patch.object(Path, "open", open_with_mount),
                mock.patch.object(guest, "role", return_value="payload"),
                mock.patch.object(guest, "boot_health", return_value={"healthy": True}),
                mock.patch.object(guest, "boot_identity", return_value=identity),
                mock.patch.object(guest, "run", side_effect=run),
            ):
                with self.assertRaisesRegex(RuntimeError, "download failed"):
                    guest.automatic_upgrade(repository + ":next")
            self.assertEqual(origin.read_text(), original)
            self.assertEqual(mount_mode, "ro")

    def test_wrong_signer_check_requires_the_expected_fulcio_rejection(self):
        repository = "ghcr.io/example/mertensia-integration"
        signer = "https://github.com/example/mertensia/.github/workflows/release.yml@refs/heads/main"
        mismatch = f'Required BuildSignerURI "{signer}-wrong-signer" not found (got "{signer}")'
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy.json"
            original = json.dumps(
                {
                    "transports": {
                        "docker": {
                            repository: [
                                {
                                    "type": "sigstoreSigned",
                                    "fulcio": {"buildSignerURI": signer},
                                },
                            ]
                        }
                    }
                }
            )
            policy.write_text(original)

            for returncode, stderr, rejected in (
                (1, mismatch, True),
                (1, "A signature was required, but no signature exists", False),
                (0, mismatch, False),
            ):
                with self.subTest(returncode=returncode, stderr=stderr):
                    calls = []

                    def switch(command, **kwargs):
                        calls.append(command)
                        self.assertIn(signer + "-wrong-signer", policy.read_text())
                        return subprocess.CompletedProcess(
                            command, returncode, stderr=stderr
                        )

                    with (
                        mock.patch.object(guest, "Path", return_value=policy),
                        mock.patch.object(guest, "role", return_value="payload"),
                        mock.patch.object(
                            guest, "status", return_value={"status": {"staged": None}}
                        ),
                        mock.patch.object(guest.tempfile, "NamedTemporaryFile"),
                        mock.patch.object(guest.subprocess, "run", side_effect=switch),
                    ):
                        if rejected:
                            self.assertTrue(
                                guest.reject_wrong_signer(
                                    repository + ":next", automatic=True
                                )["incorrect_signer_rejected"]
                            )
                            self.assertEqual(
                                calls,
                                [
                                    [
                                        "bootc",
                                        "switch",
                                        "--enforce-container-sigpolicy",
                                        repository + ":next",
                                    ],
                                    ["bootc", "upgrade", "--download-only"],
                                ],
                            )
                        else:
                            with self.assertRaisesRegex(
                                RuntimeError, f"got exit {returncode}:"
                            ) as failure:
                                guest.reject_wrong_signer(repository + ":next")
                            self.assertIn(stderr, str(failure.exception))
                    self.assertEqual(policy.read_text(), original)

    def test_existing_work_directory_is_rejected_without_changing_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            disk = work / "target.qcow2"
            disk.write_bytes(b"existing disk")
            with self.assertRaises(harness.HarnessError):
                harness.make_work_dir(work)
            self.assertEqual(disk.read_bytes(), b"existing disk")

    def test_firmware_requires_secure_boot_and_pre_enrolled_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, variables = root / "CODE.fd", root / "VARS.fd"
            code.touch()
            variables.touch()
            descriptor = root / "firmware.json"
            data = {
                "features": ["secure-boot"],
                "targets": [{"architecture": "x86_64"}],
                "mapping": {
                    "device": "flash",
                    "mode": "split",
                    "executable": {"filename": str(code), "format": "raw"},
                    "nvram-template": {"filename": str(variables), "format": "raw"},
                },
            }
            descriptor.write_text(json.dumps(data))
            with self.assertRaises(harness.HarnessError):
                harness.find_firmware(descriptor)
            data["features"].append("enrolled-keys")
            descriptor.write_text(json.dumps(data))
            selected = harness.find_firmware(descriptor)
            self.assertEqual(selected.code, code)
            self.assertEqual(selected.variables, variables)

    def test_explicit_firmware_rejects_nonregular_device_like_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, variables = root / "CODE.fd", root / "VARS.fd"
            code.touch()
            os.mkfifo(variables)
            with self.assertRaises(harness.HarnessError):
                harness.find_firmware(code=code, variables=variables)

    def test_qemu_attaches_only_new_file_disk_and_readonly_iso(self):
        args = self.args("--iso", "/tmp/integration.iso", "--accel", "tcg")
        firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
        command = harness.qemu_command(args, Path("/tmp/new-run"), firmware, live=True)
        drives = [
            command[index + 1]
            for index, value in enumerate(command)
            if value == "-drive"
        ]
        self.assertIn(
            "if=none,id=target,format=qcow2,file=/tmp/new-run/target.qcow2", drives
        )
        self.assertIn("file=/tmp/integration.iso,media=cdrom,readonly=on", drives)
        self.assertTrue(all("file=/dev/" not in value for value in drives))
        self.assertNotIn("-fsdev", command)
        self.assertNotIn("-virtfs", command)
        self.assertIn(f"virtio-blk-pci,drive=target,serial={harness.SERIAL}", command)
        self.assertIn(
            f"name=opt/org.mertensia/integration,string={harness.TOKEN}", command
        )

    def test_installed_boot_removes_cdrom_and_preserves_tpm_and_variables(self):
        args = self.args("--iso", "/tmp/integration.iso", "--accel", "tcg")
        firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
        command = harness.qemu_command(args, Path("/tmp/new-run"), firmware, live=False)
        self.assertTrue(all("media=cdrom" not in value for value in command))
        self.assertIn("socket,id=tpm,path=/tmp/new-run/swtpm.sock", command)
        self.assertIn("if=pflash,format=raw,file=/tmp/new-run/OVMF_VARS", command)

    def test_recovery_boot_exposes_console_only_through_private_unix_socket(self):
        args = self.args("--accel", "tcg")
        firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
        command = harness.qemu_command(
            args, Path("/tmp/new-run"), firmware, live=False, recovery_console=True
        )
        self.assertIn(
            "socket,id=recovery,path=/tmp/new-run/recovery.sock,server=on,wait=off",
            command,
        )
        self.assertIn("chardev:recovery", command)
        self.assertTrue(all("tcp:" not in value for value in command))

    def test_serial_recovery_prompt_matches_real_console_passphrase_requests(self):
        self.assertTrue(
            harness.SerialRecovery.PROMPT.search(
                b"Please enter passphrase for disk mertensia-root:"
            )
        )
        self.assertTrue(harness.SerialRecovery.PROMPT.search(b"Password:"))
        self.assertFalse(
            harness.SerialRecovery.PROMPT.search(b"mertensia-integration login:")
        )

    def test_serial_prompt_answer_and_split_secret_echo_are_redacted(self):
        recovery = object.__new__(harness.SerialRecovery)
        recovery.key = b"private-root-recovery"
        recovery.socket = mock.Mock()
        recovery.socket.recv.side_effect = [
            b"Please enter pass",
            b"phrase for disk root: ",
            b"private-root-",
            b"recovery\nBooted\n",
            b"",
        ]
        recovery.log = io.BytesIO()
        recovery.stop = mock.Mock()
        recovery.stop.is_set.return_value = False
        recovery.prompt_answered = False
        recovery.read()
        recovery.socket.sendall.assert_called_once_with(b"private-root-recovery\n")
        self.assertTrue(recovery.prompt_answered)
        self.assertNotIn(recovery.key, recovery.log.getvalue())
        self.assertIn(b"[redacted]", recovery.log.getvalue())

    def test_qemu_option_delimiters_in_paths_are_rejected(self):
        with self.assertRaises(harness.HarnessError):
            harness.safe_option_path(Path("/tmp/a,unsafe"))

    def test_sealed_build_signs_only_after_adding_the_agent(self):
        args = self.args("--build", "--sealed", "/tmp/disposable")
        commands, images = harness.build_commands(args, Path("/tmp/fixture"))
        seal = next(c for c in commands if "MERTENSIA_TEST_SERIAL=1" in c)
        overlay = next(c for c in commands if "INTEGRATION_ROLE=payload" in c)
        installer = next(c for c in commands if "--boot-layout" in c)
        self.assertLess(commands.index(overlay), commands.index(seal))
        self.assertLess(commands.index(seal), commands.index(installer))
        self.assertIn(overlay[overlay.index("-t") + 1], seal)
        self.assertIn(images["payload"], seal)
        self.assertEqual(installer[installer.index("--parent") + 1], images["base"])
        self.assertEqual(installer[installer.index("--source") + 1], images["payload"])
        self.assertIn("sealed-composefs", installer)
        self.assertEqual(
            seal[-2:], ["/tmp/disposable/mok.key", "/tmp/disposable/pcr.key"]
        )

    def test_exact_sealed_payload_is_never_rebuilt(self):
        args = self.args(
            "--build",
            "--sealed",
            "/tmp/public",
            "--graphical-boot",
            "--sealed-payload",
            "localhost/test:sealed",
            "--base-image",
            "localhost/test:parent",
            "--target-image",
            "ghcr.io/mertensiaos/mertensiaos:latest",
        )
        commands, images = harness.build_commands(args, Path("/tmp/fixture"))
        self.assertEqual(len(commands), 3)
        self.assertEqual(images["payload"], args.sealed_payload)
        self.assertIn(args.sealed_payload, commands[0])
        self.assertIn(args.sealed_payload, commands[-1])
        self.assertNotIn("seal-payload.sh", str(commands))
        self.assertNotIn("INTEGRATION_ROLE=payload", str(commands))

    def test_sealed_automatic_update_uses_signed_target_at_install(self):
        fixture = "ghcr.io/example/test-integration:next"
        args = self.args(
            "--build",
            "--sealed",
            "/tmp/disposable",
            "--upgrade-image",
            fixture.split(":")[0] + "@sha256:" + "a" * 64,
            "--automatic-update-image",
            fixture,
        )
        commands, images = harness.build_commands(args, Path("/tmp/fixture"))
        installer = next(c for c in commands if "--boot-layout" in c)
        self.assertEqual(installer[installer.index("--target") + 1], fixture)
        self.assertEqual(images["target"], fixture)

    def test_prebuilt_iso_can_scope_a_key_only_for_exact_sealed_updates(self):
        repository = "registry.example/test-integration"
        public = harness.ROOT / "system/config/containers/rekor.pub"
        common = [
            "--check",
            "--iso",
            "integration.iso",
            "--upgrade-image",
            repository + "@sha256:" + "a" * 64,
            "--upgrade-public-key",
            str(public),
        ]
        automatic = ["--automatic-update-image", repository + ":next"]
        exact = [
            "--sealed",
            "/tmp/public",
            "--graphical-boot",
            "--sealed-payload",
            "localhost/test:sealed",
            "--target-image",
            repository + ":next",
        ]
        with (
            mock.patch.object(
                harness, "capabilities", return_value={"ok": True}
            ) as check,
            mock.patch("sys.stdout", new_callable=io.StringIO),
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            self.assertEqual(harness.main(common + automatic + exact), 0)
            key = check.call_args.args[0].upgrade_public_key
            self.assertEqual(base64.b64decode(key).strip(), public.read_bytes().strip())
            for options in ([], automatic, exact):
                with self.subTest(options=options), self.assertRaises(SystemExit):
                    harness.main(common + options)
            check.assert_called_once()

    def test_upgrade_key_rejects_malformed_or_mixed_private_material(self):
        public = (harness.ROOT / "system/config/containers/rekor.pub").read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.pem"
            for data in (
                b"-----BEGIN PUBLIC KEY-----\ninvalid\n-----END PUBLIC KEY-----",
                b"-----BEGIN PRIVATE KEY-----",
                public + b"\n-----BEGIN PRIVATE KEY-----",
            ):
                path.write_bytes(data)
                with (
                    mock.patch("sys.stderr", new_callable=io.StringIO),
                    self.assertRaises(SystemExit),
                ):
                    self.args("--upgrade-public-key", str(path))

    def test_interrupted_verity_read_requires_correct_object_and_measurement(self):
        digest = "ab" * 64
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obj = root / digest[:2] / digest[2:]
            obj.parent.mkdir()
            obj.write_bytes(b"test")
            warning = (
                f"overlayfs: lower file '{obj.name}' failed to load fs-verity info"
            )
            journal = "fs-verity: Error -4 getting verity descriptor size\n" + warning
            with self.assertRaises(RuntimeError):
                guest.verify_interrupted_reads(warning, root)
            with mock.patch.object(guest.fcntl, "ioctl") as measure:
                with self.assertRaises(RuntimeError):
                    guest.verify_interrupted_reads(journal, root)

                def measured(stream, request, result):
                    result[:] = b"\x02\x00\x40\x00" + bytes.fromhex(digest)

                measure.side_effect = measured
                self.assertEqual(
                    guest.verify_interrupted_reads(journal, root), [digest]
                )

    def test_sealed_policy_rejects_weak_or_mismatched_boot(self):
        metadata = {
            "keyslots": {"0": {}, "1": {}},
            "tokens": {
                "0": {
                    "type": "systemd-tpm2",
                    "tpm2-pcrs": [7, 12, 13],
                    "tpm2_pubkey_pcrs": [11],
                }
            },
        }
        digest = "a" * 128
        deployment = {
            "bootType": "Uki",
            "bootloader": "systemd",
            "missingVerityAllowed": False,
            "verity": digest,
        }
        cmdline = "root=gpt-auto composefs.digest=v1-sha512-12:" + digest

        def verify(**changes):
            guest.verify_sealed_policy(
                metadata, {"composefs": dict(deployment, **changes)}, cmdline
            )

        verify()
        for change in (
            {"verity": "b" * 128},
            {"missingVerityAllowed": True},
            {"bootType": "Split"},
        ):
            with self.assertRaises(RuntimeError):
                verify(**change)
        metadata["tokens"]["0"]["tpm2-pcrs"] = [7]
        with self.assertRaises(RuntimeError):
            verify()

    def test_build_uses_production_files_and_separate_test_overlays(self):
        args = self.args("--build")
        commands, images = harness.build_commands(args, Path("/tmp/new-run"))
        self.assertEqual(
            commands[0][1:4], [str(harness.INPUT_BUILDER), "build", "payload"]
        )
        self.assertTrue(
            any("INTEGRATION_ROLE=payload" in command for command in commands)
        )
        live = next(c for c in commands if "INTEGRATION_ROLE=live" in c)
        self.assertIn("--squash-all", live)
        self.assertIn("bootc-generic-iso", commands[-1])
        self.assertIn(images["payload"], commands[-1])
        self.assertTrue(all("push" not in command for command in commands))
        self.assertTrue(
            all(
                "Containerfile.dev" not in value
                for command in commands
                for value in command
            )
        )
        installer = next(
            command
            for command in commands
            if command[1:4] == [str(harness.INPUT_BUILDER), "build", "installer"]
        )
        self.assertEqual(installer[installer.index("--parent") + 1], images["base"])
        self.assertEqual(installer[installer.index("--source") + 1], images["payload"])

    def test_live_test_boot_retains_install_requirements_and_exposes_serial_diagnostics(
        self,
    ):
        def kernel_arguments(path):
            text = path.read_text()
            line = re.search(r'^\s*linux:\s*"([^"]+)"', text, re.MULTILINE)
            self.assertIsNotNone(line)
            return shlex.split(line.group(1))

        production = kernel_arguments(harness.ROOT / "installer/config/iso.yaml")
        integration = kernel_arguments(Path(__file__).with_name("iso.yaml"))
        for argument in production:
            if argument not in {"quiet", "rhgb"}:
                self.assertIn(argument, integration)
        self.assertNotIn("quiet", integration)
        self.assertNotIn("rhgb", integration)
        self.assertIn("console=ttyS0,115200n8", integration)
        self.assertIn("rd.plymouth=0", integration)

    def test_startup_failure_is_reported_without_waiting_for_boot_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            process = mock.Mock()
            process.poll.return_value = 0
            firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
            with (
                mock.patch.object(harness.subprocess, "Popen", return_value=process),
                mock.patch.object(harness, "wait_path"),
                mock.patch.object(harness.socket, "socket"),
                mock.patch.object(
                    harness.Guest,
                    "receive",
                    return_value={
                        "type": "startup-error",
                        "protocol": 1,
                        "error": "test disk serial does not match",
                    },
                ),
            ):
                with self.assertRaisesRegex(
                    harness.HarnessError,
                    "integration guest startup failed: test disk serial",
                ):
                    harness.Guest(
                        self.args("--iso", "/tmp/integration.iso"), work, firmware, True
                    )

    def test_boot_timeout_identifies_stage_process_state_and_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            process = mock.Mock()
            process.poll.return_value = None
            firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
            with (
                mock.patch.object(harness.subprocess, "Popen", return_value=process),
                mock.patch.object(harness, "wait_path"),
                mock.patch.object(harness.socket, "socket"),
                mock.patch.object(
                    harness.Guest, "receive", side_effect=socket.timeout()
                ),
            ):
                with self.assertRaises(harness.HarnessError) as raised:
                    harness.Guest(
                        self.args(
                            "--iso", "/tmp/integration.iso", "--boot-timeout", "2"
                        ),
                        work,
                        firmware,
                        True,
                    )
            message = str(raised.exception)
            self.assertIn("after 2s", message)
            self.assertIn("live ISO", message)
            self.assertIn("QEMU is still running", message)
            self.assertIn("live.serial.log", message)
            self.assertIn("qemu-live.log", message)

    def test_graphical_timeout_reports_input_state_without_a_serial_log_or_key(self):
        firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
        args = self.args("--graphical-boot", "--boot-timeout", "2")
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(harness.subprocess, "Popen"),
            mock.patch.object(harness, "wait_path"),
            mock.patch.object(harness.socket, "socket"),
            mock.patch.object(harness, "GraphicalBoot") as graphics,
            mock.patch.object(harness.Guest, "receive", side_effect=socket.timeout()),
        ):
            graphics.return_value.splash_seen = True
            graphics.return_value.prompt_answered = False
            graphics.return_value.error = "graphical boot observation failed"
            with self.assertRaises(harness.HarnessError) as raised:
                harness.Guest(
                    args, Path(directory), firmware, False, recovery_key="private-key"
                )
        message = str(raised.exception)
        self.assertIn("graphical boot observation failed", message)
        self.assertIn("recovery input sent=False", message)
        self.assertNotIn(".serial.log", message)
        self.assertNotIn("private-key", message)

    def test_dry_run_never_hands_off_an_existing_work_directory(self):
        firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(harness, "capabilities", return_value={"ok": True}),
            mock.patch.object(harness, "find_firmware", return_value=firmware),
            mock.patch.object(harness, "handoff_diagnostics") as handoff,
            mock.patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            self.assertEqual(harness.main(["--dry-run", "--work-dir", directory]), 0)
            self.assertEqual(len(json.loads(output.getvalue())["commands"]), 2)
            handoff.assert_not_called()

    def test_sudo_handoff_changes_reports_and_directory_but_not_private_tpm_state(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            report, log = work / "result.json", work / "build.log"
            report.write_text("{}")
            log.write_text("build log")
            state = work / "tpm"
            state.mkdir()
            private = state / "private-state"
            private.write_text("private")
            changed = []

            def record(descriptor, uid, gid):
                changed.append((os.fstat(descriptor).st_ino, uid, gid))

            with (
                mock.patch.object(harness.os, "geteuid", return_value=0),
                mock.patch.dict(
                    harness.os.environ, {"SUDO_UID": "1001", "SUDO_GID": "1002"}
                ),
                mock.patch.object(harness.os, "fchown", side_effect=record),
                mock.patch.object(harness.os, "fchmod"),
            ):
                harness.handoff_diagnostics(work)
            self.assertEqual(
                {inode for inode, _uid, _gid in changed},
                {work.stat().st_ino, report.stat().st_ino, log.stat().st_ino},
            )
            self.assertTrue(
                all((uid, gid) == (1001, 1002) for _inode, uid, gid in changed)
            )
            self.assertNotIn(
                private.stat().st_ino, {inode for inode, _uid, _gid in changed}
            )

    def test_nonroot_caller_cannot_trigger_handoff_using_forged_sudo_environment(self):
        with (
            mock.patch.object(harness.os, "geteuid", return_value=1000),
            mock.patch.dict(
                harness.os.environ, {"SUDO_UID": "1001", "SUDO_GID": "1002"}
            ),
            mock.patch.object(harness.os, "fchown") as changed,
        ):
            harness.handoff_diagnostics(Path("/tmp/not-opened"))
        changed.assert_not_called()

    def test_reports_record_failures_and_explicitly_skip_unrun_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = harness.Results(root, root / "junit.xml")
            results.step("boot", lambda: {"secure_boot": True})
            results.skip("upgrade", "no signed update image supplied")
            with self.assertRaises(harness.HarnessError):
                results.step(
                    "login",
                    lambda: (_ for _ in ()).throw(harness.HarnessError("PAM failed")),
                )
            report = json.loads((root / "result.json").read_text())
            self.assertFalse(report["passed"])
            self.assertEqual(
                [step["status"] for step in report["steps"]],
                ["passed", "skipped", "failed"],
            )
            xml = ET.parse(root / "junit.xml").getroot()
            self.assertEqual(xml.attrib["failures"], "1")
            self.assertEqual(xml.attrib["skipped"], "1")

    def test_reports_never_store_passwords_or_recovery_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = harness.Results(root, root / "junit.xml")
            results.secrets.extend(["secret-password", "secret-recovery-key"])
            results.step(
                "check",
                lambda: {
                    "password": "secret-password",
                    "recovery_key": "secret-recovery-key",
                    "message": "secret-password secret-recovery-key",
                },
            )
            text = (root / "result.json").read_text() + (root / "junit.xml").read_text()
            self.assertNotIn("secret-password", text)
            self.assertNotIn("secret-recovery-key", text)
            self.assertIn("[redacted]", text)

    def test_interrupted_or_partial_run_is_never_reported_as_passed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = harness.Results(root)
            results.step("boot", lambda: {"secure_boot": True})
            report = json.loads((root / "result.json").read_text())
            self.assertFalse(report["complete"])
            self.assertFalse(report["passed"])
            results.complete = True
            results.save()
            self.assertTrue(json.loads((root / "result.json").read_text())["passed"])

    def test_junit_cannot_escape_work_directory_or_follow_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            outside = root / "outside.xml"
            outside.write_text("preserve me")
            with self.assertRaises(harness.HarnessError):
                harness.Results(work, outside)
            link = work / "report.xml"
            link.symlink_to(outside)
            with self.assertRaises(harness.HarnessError):
                harness.Results(work, link)
            self.assertEqual(outside.read_text(), "preserve me")

    def test_junit_rejects_nonregular_report_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fifo = root / "report.xml"
            os.mkfifo(fifo)
            with self.assertRaises(harness.HarnessError):
                harness.Results(root, fifo)

    def test_protocol_secrets_stay_in_memory_and_progress_is_sanitized(self):
        guest = object.__new__(harness.Guest)
        guest.args = self.args()
        guest.socket = mock.Mock()
        guest.stream = mock.Mock()
        guest.counter = 0
        guest.secret = None
        known_secrets = []
        guest.on_secret = known_secrets.append
        guest.redact = lambda value: value.replace("private-key", "[redacted]")
        guest.receive = mock.Mock(
            side_effect=[
                {"type": "secret", "recovery_key": "private-key"},
                {"type": "progress", "event": {"event": "phase", "id": "finalize"}},
                {"type": "result", "id": 1, "ok": True, "result": {"installed": True}},
            ]
        )
        with mock.patch("builtins.print") as printed:
            self.assertEqual(guest.command("install"), {"installed": True})
        self.assertEqual(guest.secret, "private-key")
        self.assertEqual(known_secrets, ["private-key"])
        self.assertNotIn("private-key", str(printed.call_args_list))

    def test_default_artifacts_do_not_follow_a_ram_backed_tmpdir(self):
        with (
            mock.patch.dict(os.environ, {"TMPDIR": "/dev/shm"}),
            mock.patch.object(
                harness.tempfile, "mkdtemp", return_value="/var/tmp/mertensia-iso-new"
            ) as create,
        ):
            self.assertEqual(
                harness.make_work_dir(None), Path("/var/tmp/mertensia-iso-new")
            )
        create.assert_called_once_with(prefix="mertensia-iso-", dir="/var/tmp")

    def test_final_cli_errors_redact_guest_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            iso = root / "integration.iso"
            iso.touch()
            firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))

            def fail(_args, _work, _firmware, results):
                results.secrets.append("private-test-key")
                raise harness.HarnessError("operation failed with private-test-key")

            with (
                mock.patch.object(harness, "capabilities", return_value={"ok": True}),
                mock.patch.object(harness, "find_firmware", return_value=firmware),
                mock.patch.object(harness, "run_suite", side_effect=fail),
                mock.patch("builtins.print") as printed,
            ):
                self.assertEqual(
                    harness.main(
                        ["--iso", str(iso), "--work-dir", str(root / "new-run")]
                    ),
                    1,
                )
            self.assertNotIn("private-test-key", str(printed.call_args_list))
            self.assertIn("[redacted]", str(printed.call_args_list))

    def test_failed_tpm_startup_kills_stuck_process_and_closes_log(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            process = mock.Mock()
            process.poll.return_value = None
            process.wait.side_effect = [subprocess.TimeoutExpired("swtpm", 20), 0]
            firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
            with (
                mock.patch.object(harness.subprocess, "run"),
                mock.patch.object(harness.shutil, "copyfile"),
                mock.patch.object(
                    harness.subprocess, "Popen", return_value=process
                ) as launched,
                mock.patch.object(
                    harness,
                    "wait_path",
                    side_effect=harness.HarnessError("startup failed"),
                ),
            ):
                with self.assertRaises(harness.HarnessError):
                    harness.run_suite(
                        self.args(), work, firmware, harness.Results(work)
                    )
            process.terminate.assert_called_once()
            process.kill.assert_called_once()
            self.assertTrue(launched.call_args.kwargs["stdout"].closed)

    def test_each_boot_restarts_swtpm_and_preserves_the_selected_state(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            processes = []
            state_directories = []

            def start_tpm(argv, **kwargs):
                state = Path(argv[argv.index("--tpmstate") + 1].removeprefix("dir="))
                marker = state / "enrolled-key"
                if state in state_directories:
                    self.assertEqual(marker.read_text(), "persistent TPM identity")
                else:
                    marker.write_text("persistent TPM identity")
                state_directories.append(state)
                process = mock.Mock()
                process.poll.return_value = None
                processes.append(process)
                return process

            def boot_guest(*args, **kwargs):
                process = processes[-1]
                self.assertIsNone(
                    process.poll(), "QEMU must not reuse a shut-down swtpm process"
                )
                instance = mock.Mock()
                instance.secret = "private-test-recovery-key"
                instance.command.return_value = {"digest": "original-deployment"}
                instance.check_root.return_value = {"digest": "original-deployment"}
                instance.serial.prompt_answered = True
                # QEMU's normal shutdown also shuts down swtpm, removing its
                # control socket. The next boot must start a fresh emulator.
                instance.poweroff.side_effect = lambda: setattr(
                    process.poll, "return_value", 0
                )
                return instance

            firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
            with (
                mock.patch.object(harness.subprocess, "run"),
                mock.patch.object(harness.shutil, "copyfile"),
                mock.patch.object(harness.subprocess, "Popen", side_effect=start_tpm),
                mock.patch.object(harness, "wait_path"),
                mock.patch.object(harness, "Guest", side_effect=boot_guest),
                mock.patch("builtins.print"),
            ):
                harness.run_suite(self.args(), work, firmware, harness.Results(work))
            self.assertEqual(
                state_directories,
                [
                    work / name
                    for name in (
                        "tpm",
                        "tpm",
                        "tpm",
                        "tpm-recovery",
                        "tpm",
                    )
                ],
            )
            self.assertTrue(all(process.poll() == 0 for process in processes))


class GreenbootRecoveryTests(unittest.TestCase):
    def test_graphical_handoff_is_required_only_after_a_healthy_recovery(self):
        failed, restored = mock.Mock(), mock.Mock()
        failed.command.return_value = {"healthy": False, "digest": "broken"}
        failed.wait_for_reboot.return_value = True
        restored.command.return_value = {"healthy": True, "digest": "original"}
        restored.verify_graphical_handoff.side_effect = harness.HarnessError(
            "no display"
        )
        with self.assertRaisesRegex(harness.HarnessError, "no display"):
            harness.follow_greenboot(
                mock.Mock(side_effect=[failed, restored]), "original"
            )
        failed.verify_graphical_handoff.assert_not_called()
        restored.verify_graphical_handoff.assert_called_once()
        failed.close.assert_called_once()
        restored.close.assert_called_once()

    def test_follows_expected_reboots_then_checks_restored_digest(self):
        ready = mock.Mock()
        ready.command.return_value = {"healthy": True, "digest": "original"}
        boot = mock.Mock(
            side_effect=[
                harness.ExpectedReboot("retry"),
                harness.ExpectedReboot("retry"),
                ready,
            ]
        )
        instance, result = harness.follow_greenboot(boot, "original")
        self.assertIs(instance, ready)
        self.assertEqual(result["automatic_reboots"], 2)
        ready.verify_graphical_handoff.assert_called_once()
        ready.close.assert_not_called()

    def test_running_unhealthy_guest_is_never_force_rebooted(self):
        stopped = mock.Mock()
        stopped.command.return_value = {
            "healthy": False,
            "digest": "original",
            "manual_intervention": True,
        }
        stopped.wait_for_reboot.return_value = False
        instance, summary = harness.follow_greenboot(
            lambda: stopped, "original", terminal_unhealthy=True
        )
        self.assertIs(instance, stopped)
        self.assertTrue(summary["manual_intervention"])
        stopped.close.assert_not_called()

    def test_automatic_reboot_budget_is_enforced(self):
        boot = mock.Mock(side_effect=harness.ExpectedReboot("retry"))
        with self.assertRaisesRegex(harness.HarnessError, "3-reboot recovery limit"):
            harness.follow_greenboot(boot, "original", max_reboots=3)
        self.assertEqual(boot.call_count, 4)

    def test_wrong_digest_and_unexpected_success_fail_acceptance(self):
        for terminal, digest in ((False, "wrong"), (True, "original")):
            instance = mock.Mock()
            instance.command.return_value = {"healthy": True, "digest": digest}
            with self.assertRaises(harness.HarnessError):
                harness.follow_greenboot(
                    lambda: instance, "original", terminal_unhealthy=terminal
                )
            instance.close.assert_called_once()

    def test_only_explicit_recovery_channel_closures_can_mean_reboot(self):
        for expected in (True, False):
            instance = object.__new__(harness.Guest)
            instance.stream = mock.Mock()
            instance.stream.readline.return_value = b""
            instance.process = mock.Mock()
            instance.process.wait.return_value = -9
            instance.expect_reboot = expected
            instance.wait_for_reboot = mock.Mock(return_value=True)
            exception = harness.ExpectedReboot if expected else harness.HarnessError
            with self.assertRaises(exception) as failure:
                instance.receive()
            self.assertEqual(instance.wait_for_reboot.call_count, int(expected))
            if not expected:
                self.assertIn("QEMU exited with status -9", str(failure.exception))

    def test_unhealthy_guest_without_diagnostic_fails_instead_of_passing(self):
        instance = mock.Mock()
        instance.command.return_value = {
            "healthy": False,
            "digest": "original",
            "manual_intervention": False,
        }
        instance.wait_for_reboot.return_value = False
        with self.assertRaisesRegex(
            harness.HarnessError, "manual-intervention diagnostic"
        ):
            harness.follow_greenboot(
                lambda: instance, "original", terminal_unhealthy=True
            )

    def test_failed_automatic_recovery_reports_the_booted_digest_and_health_journal(
        self,
    ):
        instance = mock.Mock()
        instance.command.return_value = {
            "healthy": False,
            "digest": "original",
            "journal": "Desktop readiness timed out",
        }
        instance.wait_for_reboot.return_value = False
        with self.assertRaisesRegex(
            harness.HarnessError,
            "did not reboot.*original.*Desktop readiness timed out",
        ):
            harness.follow_greenboot(lambda: instance, "original")
        instance.close.assert_called_once()

    def test_recovery_options_require_distinct_signed_fixtures_in_one_repository(self):
        base = "ghcr.io/example/mertensia-integration:"
        invalid = [
            ["--require-greenboot-recovery"],
            ["--greenboot-failure-image", base + "bad"],
            [
                "--upgrade-image",
                base + "good",
                "--greenboot-failure-image",
                base + "good",
            ],
            [
                "--upgrade-image",
                base + "good",
                "--greenboot-failure-image",
                "ghcr.io/other/another-integration:bad",
            ],
        ]
        for arguments in invalid:
            with (
                self.subTest(arguments=arguments),
                mock.patch("sys.stderr", new_callable=io.StringIO),
                self.assertRaises(SystemExit) as error,
            ):
                harness.main(arguments + ["--check"])
            self.assertEqual(error.exception.code, 2)

    def test_transient_fixture_fails_once_and_is_guarded(self):
        original = Path.read_text
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)

            def read(path, *args, **kwargs):
                if path.name == "health-mode":
                    return "transient"
                if path.name == "revision":
                    return "test-revision"
                return original(path, *args, **kwargs)

            with (
                mock.patch.object(guest, "guard_guest") as guard,
                mock.patch.object(guest, "role", return_value="payload"),
                mock.patch.object(guest, "TEST_STATE", state),
                mock.patch.object(Path, "read_text", read),
            ):
                self.assertEqual(guest.health_fixture(), 1)
                self.assertEqual(guest.health_fixture(), 0)
            self.assertEqual(guard.call_count, 2)

    def test_numbered_boot_diagnostics_never_overwrite_an_earlier_boot(self):
        args = harness.parser().parse_args([])
        firmware = harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd"))
        first = harness.qemu_command(
            args, Path("/tmp/run"), firmware, live=False, boot_label="001"
        )
        second = harness.qemu_command(
            args, Path("/tmp/run"), firmware, live=False, boot_label="002"
        )
        self.assertIn("file:/tmp/run/installed-001.serial.log", first)
        self.assertIn("file:/tmp/run/installed-002.serial.log", second)
        self.assertIn("-no-reboot", first)

    def test_boot_mount_mode_is_restored_even_when_fixture_write_fails(self):
        with mock.patch.object(
            guest, "run", side_effect=["ro,relatime", "", ""]
        ) as run:
            with self.assertRaises(OSError):
                with guest.writable_mount("/boot"):
                    raise OSError("injected write failure")
        self.assertEqual(
            run.call_args_list[-1].args[0], ["mount", "-o", "remount,ro", "/boot"]
        )

    def test_failed_fixture_cannot_run_outside_the_guarded_guest(self):
        with (
            mock.patch.object(
                guest, "guard_guest", side_effect=RuntimeError("not a disposable guest")
            ),
            mock.patch.object(Path, "read_text") as read,
        ):
            with self.assertRaisesRegex(RuntimeError, "not a disposable guest"):
                guest.health_fixture()
        read.assert_not_called()


class TestSigningPolicyTests(unittest.TestCase):
    def test_release_candidate_trust_is_exact_and_removed_after_staging(self):
        repository = add_test_policy.RELEASE_REPOSITORY
        digest = "sha256:" + "a" * 64
        candidate = f"{repository}-integration@{digest}"
        path = harness.ROOT / "system/config/containers/bootc-policy.json"
        original = path.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / "etc/containers/mertensia-bootc-policy.json"
            registries = policy.parent / "registries.d/mertensia-candidate-test.yaml"
            registries.parent.mkdir(parents=True)
            policy.write_bytes(original)

            def check_scope(image):
                self.assertEqual(image, candidate)
                rules = json.loads(policy.read_bytes())["transports"]["docker"]
                self.assertEqual(set(rules), {repository, candidate})
                self.assertEqual(rules[candidate], rules[repository])
                self.assertIn(json.dumps(candidate), registries.read_text())
                return {"staged_digest": digest}

            with (
                mock.patch.object(guest, "role", return_value="payload"),
                mock.patch.object(
                    guest, "Path", side_effect=lambda value: root / value.lstrip("/")
                ),
                mock.patch.object(guest, "stage_upgrade", side_effect=check_scope),
            ):
                guest.stage_candidate(candidate)
            self.assertEqual(policy.read_bytes(), original)
            self.assertFalse(registries.exists())

    def test_candidate_key_and_policy_are_removed_when_staging_fails(self):
        repository = add_test_policy.RELEASE_REPOSITORY
        candidate = repository + "-integration@sha256:" + "a" * 64
        original = (
            harness.ROOT / "system/config/containers/bootc-policy.json"
        ).read_bytes()
        public_key = b"-----BEGIN PUBLIC KEY-----\nfixture\n-----END PUBLIC KEY-----\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / "etc/containers/mertensia-bootc-policy.json"
            registries = policy.parent / "registries.d/mertensia-candidate-test.yaml"
            key = root / "etc/pki/containers/mertensia-candidate-test.pub"
            registries.parent.mkdir(parents=True)
            key.parent.mkdir(parents=True)
            policy.write_bytes(original)

            def fail_staging(image):
                self.assertEqual(image, candidate)
                self.assertEqual(key.read_bytes(), public_key)
                rules = json.loads(policy.read_bytes())["transports"]["docker"]
                self.assertEqual(set(rules), {repository, candidate})
                self.assertEqual(rules[candidate][0]["keyPath"], str(key))
                self.assertIn("fulcio", rules[repository][0])
                raise RuntimeError("deployment failed")

            with (
                mock.patch.object(guest, "role", return_value="payload"),
                mock.patch.object(
                    guest, "Path", side_effect=lambda value: root / value.lstrip("/")
                ),
                mock.patch.object(guest, "stage_upgrade", side_effect=fail_staging),
                self.assertRaisesRegex(RuntimeError, "deployment failed"),
            ):
                guest.stage_candidate(
                    candidate, base64.b64encode(public_key).decode("ascii")
                )
            self.assertEqual(policy.read_bytes(), original)
            self.assertFalse(registries.exists())
            self.assertFalse(key.exists())

    def setUp(self):
        self.policy = add_test_policy

    def test_narrow_test_scope_keeps_production_trust_and_default_reject(self):
        original = {
            "default": [{"type": "reject"}],
            "transports": {
                "docker": {
                    "ghcr.io/mertensiaos/mertensiaos": [
                        {"type": "sigstoreSigned", "keyPath": "/production.pub"}
                    ]
                }
            },
        }
        updated = self.policy.add_scope(
            original, "ghcr.io/example/mertensia-integration:next"
        )
        self.assertEqual(updated["default"], [{"type": "reject"}])
        self.assertEqual(
            updated["transports"]["docker"]["ghcr.io/mertensiaos/mertensiaos"][0][
                "keyPath"
            ],
            "/production.pub",
        )
        self.assertEqual(
            updated["transports"]["docker"]["ghcr.io/example/mertensia-integration"][0][
                "signedIdentity"
            ],
            {"type": "matchRepository"},
        )

    def test_keyless_fixtures_inherit_workflow_identity_only_for_the_project_repository(
        self,
    ):
        policy = json.loads(
            (harness.ROOT / "system/config/containers/bootc-policy.json").read_text()
        )
        release_repo = "ghcr.io/mertensiaos/mertensiaos"
        fixture_repo = release_repo + "-integration"
        with self.assertRaises(ValueError):
            self.policy.add_scope(
                policy, "ghcr.io/example/integration:next", public_key=False
            )
        updated = self.policy.add_scope(
            policy, fixture_repo + ":next", public_key=False
        )
        rules = updated["transports"]["docker"]
        self.assertEqual(rules[fixture_repo], rules[release_repo])
        rules[fixture_repo][0]["fulcio"]["buildSignerURI"] = (
            "changed in the test overlay"
        )
        self.assertIn(
            "release.yml@refs/heads/main",
            rules[release_repo][0]["fulcio"]["buildSignerURI"],
        )

    def test_test_key_cannot_replace_production_or_existing_trust(self):
        with self.assertRaises(ValueError):
            self.policy.add_scope(
                {"default": [{"type": "reject"}]},
                "ghcr.io/mertensiaos/mertensiaos:latest",
            )
        with self.assertRaises(ValueError):
            self.policy.add_scope(
                {"default": [{"type": "insecureAcceptAnything"}]},
                "ghcr.io/example/integration:next",
            )
        with self.assertRaises(ValueError):
            self.policy.add_scope(
                {
                    "default": [{"type": "reject"}],
                    "transports": {"docker": {"ghcr.io/example/integration": []}},
                },
                "ghcr.io/example/integration:next",
            )


class TPMUnlockResultTests(unittest.TestCase):
    def test_sealed_boot_waits_for_desktop_before_testing_either_tpm(self):
        for expect_tpm in (True, False):
            with self.subTest(expect_tpm=expect_tpm):
                instance = harness.Guest.__new__(harness.Guest)
                instance.args = SimpleNamespace(sealed=Path("/test-keys"))
                instance.command = mock.Mock(
                    side_effect=[{"healthy": True}, {"digest": "booted"}]
                )
                result = instance.check_root("fixture", expect_tpm=expect_tpm)
                self.assertEqual(result, {"digest": "booted"})
                self.assertEqual(
                    instance.command.call_args_list,
                    [
                        mock.call("boot-health"),
                        mock.call(
                            "root-checks", recovery_key="fixture", expect_tpm=expect_tpm
                        ),
                    ],
                )

    def test_sealed_health_failure_stops_before_token_check(self):
        instance = harness.Guest.__new__(harness.Guest)
        instance.args = SimpleNamespace(sealed=Path("/test-keys"))
        instance.command = mock.Mock(return_value={"healthy": False})
        with self.assertRaisesRegex(harness.HarnessError, "desktop health"):
            instance.check_root("fixture")
        instance.command.assert_called_once_with("boot-health")

    def test_unsealed_root_check_does_not_wait_for_signed_boot_phases(self):
        instance = harness.Guest.__new__(harness.Guest)
        instance.args = SimpleNamespace(sealed=None)
        instance.command = mock.Mock()
        instance.check_root("fixture", expect_offline=True)
        instance.command.assert_called_once_with(
            "root-checks", recovery_key="fixture", expect_offline=True
        )

    def test_original_tpm_requires_success(self):
        for code in (0, 1, 2, 4, -9):
            with self.subTest(code=code):
                result = SimpleNamespace(
                    returncode=code, stderr="TPM key integrity check failed"
                )
                if code == 0:
                    guest.check_tpm_unlock(result, expect_tpm=True)
                else:
                    with self.assertRaisesRegex(RuntimeError, "TPM unlock returned"):
                        guest.check_tpm_unlock(result, expect_tpm=True)

    def test_replacement_tpm_accepts_only_known_key_rejection_diagnostics(self):
        for code in (1, 2):
            for diagnostic in (
                "Failed to unseal secret using TPM2: State not recoverable",
                "TPM key integrity check failed. Key enrolled in superblock most likely does not belong to this TPM.",
            ):
                with self.subTest(code=code, diagnostic=diagnostic):
                    guest.check_tpm_unlock(
                        SimpleNamespace(returncode=code, stderr=diagnostic),
                        expect_tpm=False,
                    )

    def test_operational_errors_and_unexpected_success_do_not_prove_rejection(self):
        for code, diagnostic in (
            (0, ""),
            (1, "Failed to create TPM2 context: State not recoverable"),
            (1, "Failed to load external token plugin systemd-tpm2"),
            (1, "No signature for current PCR policy in TPM2 signature JSON"),
            (1, "Unknown option"),
            (2, "Permission denied"),
            (2, "No key available with this token"),
            (4, "TPM key integrity check failed"),
            (-9, "Failed to unseal secret using TPM2: State not recoverable"),
        ):
            with (
                self.subTest(code=code, diagnostic=diagnostic),
                self.assertRaisesRegex(RuntimeError, "Expected TPM key rejection"),
            ):
                guest.check_tpm_unlock(
                    SimpleNamespace(returncode=code, stderr=diagnostic),
                    expect_tpm=False,
                )


class GuestGuardContractTests(unittest.TestCase):
    def setUp(self):
        self.guest = guest

    def hardware_serial(self):
        args = harness.parser().parse_args(["--accel", "tcg"])
        command = harness.qemu_command(
            args,
            Path("/tmp/new-run"),
            harness.Firmware(Path("/tmp/CODE.fd"), Path("/tmp/VARS.fd")),
            live=False,
        )
        device = next(value for value in command if value.startswith("virtio-blk-pci,"))
        serial = device.split("serial=", 1)[1]
        # The Linux virtio block ABI exposes VIRTIO_BLK_ID_BYTES=20; model the
        # actual device truncation, not a comparison of two local constants.
        self.assertLessEqual(len(serial.encode()), 20)
        return serial.encode()[:20].decode()

    def test_guest_guard_accepts_the_serial_exposed_by_the_host_transport(self):
        disk = json.dumps(
            {"blockdevices": [{"path": "/dev/vda", "type": "disk", "ro": False}]}
        )
        with (
            mock.patch.object(self.guest.os, "geteuid", return_value=0),
            mock.patch.object(self.guest, "GUARD") as guard,
            mock.patch.object(
                self.guest, "run", side_effect=["qemu", self.hardware_serial(), disk]
            ),
        ):
            guard.read_bytes.return_value = self.guest.TOKEN
            self.guest.guard_guest()

    def test_guest_guard_rejects_a_mismatched_disk_serial(self):
        with (
            mock.patch.object(self.guest.os, "geteuid", return_value=0),
            mock.patch.object(self.guest, "GUARD") as guard,
            mock.patch.object(
                self.guest, "run", side_effect=["qemu", "UNRELATED-DISK"]
            ),
        ):
            guard.read_bytes.return_value = self.guest.TOKEN
            with self.assertRaisesRegex(
                RuntimeError, "test disk serial does not match"
            ):
                self.guest.guard_guest()

    def test_guest_guard_rejects_an_additional_writable_disk(self):
        disks = json.dumps(
            {
                "blockdevices": [
                    {"path": path, "type": "disk", "ro": False}
                    for path in ("/dev/vda", "/dev/vdb")
                ]
            }
        )
        with (
            mock.patch.object(self.guest.os, "geteuid", return_value=0),
            mock.patch.object(self.guest, "GUARD") as guard,
            mock.patch.object(
                self.guest, "run", side_effect=["qemu", self.hardware_serial(), disks]
            ),
        ):
            guard.read_bytes.return_value = self.guest.TOKEN
            with self.assertRaisesRegex(RuntimeError, "exactly one writable disk"):
                self.guest.guard_guest()


if __name__ == "__main__":
    unittest.main()
