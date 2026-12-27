import io
import json
import stat
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mertensia.installer import (
    backend,
    commands as protocol,
    constants,
    deployment as images,
    devices as hardware,
    recovery,
)


ROOT = Path(__file__).resolve().parents[2]


class InstallerBackendTests(unittest.TestCase):
    def disk(self):
        return {
            "path": "/dev/test",
            "stable_path": "/dev/test",
            "device_id": 123,
            "size": 40 * 1024**3,
            "serial": "test",
            "disk_sequence": 1,
        }

    @contextmanager
    def retained_state(
        self, phase="installed", *, recovery_key_only=False, sealed=False
    ):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(constants, "STATE_ROOT", Path(directory) / "state")
            )
            work, state = recovery.new_state(
                self.disk(),
                "/dev/test2" if sealed else "/dev/test3",
                recovery_key_only=recovery_key_only,
                mok_fingerprint="A" * 64 if sealed else None,
            )
            state["phase"] = phase
            recovery.save_state(work, state)
            original_stat = recovery.os.stat

            def device_stat(path, *args, **kwargs):
                if str(path) == "/dev/test":
                    return SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=123)
                return original_stat(path, *args, **kwargs)

            stack.enter_context(
                mock.patch.object(recovery.os, "stat", side_effect=device_stat)
            )
            stack.enter_context(mock.patch.object(hardware, "assert_disk_identity"))
            stack.enter_context(
                mock.patch.object(
                    hardware, "partition_path", side_effect=lambda disk, n: f"{disk}{n}"
                )
            )
            yield work, state, stack

    def test_sealed_recovery_reads_the_second_partition(self):
        with self.retained_state("prepared", sealed=True) as (work, state, stack):
            self.assertTrue(state["recovery_key_only"])
            self.assertEqual(
                recovery.read_state("/dev/test", verify_volume=False), (work, state)
            )
            probe = stack.enter_context(
                mock.patch.object(
                    recovery.subprocess,
                    "run",
                    return_value=SimpleNamespace(
                        returncode=0,
                        stdout=state["luks_uuid"],
                        stderr="",
                    ),
                )
            )
            self.assertEqual(recovery.prepared_volume_status(state), "matching")
            self.assertEqual(probe.call_args.args[0][-1], "/dev/test2")

    def test_disk_list_excludes_live_media_and_read_only_disks(self):
        devices = [
            {"path": "/dev/live", "type": "disk", "size": 40 * 1024**3},
            {
                "path": "/dev/parent",
                "type": "disk",
                "size": 40 * 1024**3,
                "children": [{"path": "/dev/live-partition", "type": "part"}],
            },
            {"path": "/dev/readonly", "type": "disk", "ro": True, "size": 40 * 1024**3},
            {
                "path": "/dev/target",
                "type": "disk",
                "size": 40 * 1024**3,
                "model": " Test disk ",
                "serial": " serial-1 ",
                "disk-seq": 1,
            },
        ]
        with (
            mock.patch.object(
                protocol,
                "run",
                return_value=SimpleNamespace(
                    stdout=json.dumps({"blockdevices": devices})
                ),
            ),
            mock.patch.object(hardware, "disk_busy_reason", return_value=None),
            mock.patch.object(
                hardware,
                "live_backing_devices",
                return_value={"/dev/live", "/dev/live-partition"},
            ),
        ):
            disks = hardware.list_disks()
        self.assertEqual([disk["path"] for disk in disks], ["/dev/target"])
        self.assertEqual(disks[0]["model"], "Test disk")
        self.assertEqual(disks[0]["serial"], "serial-1")

    def test_selected_disk_must_be_large_and_a_block_device(self):
        disk = {
            "path": "/dev/test-disk",
            "stable_path": "/dev/test-disk",
            "size": constants.MINIMUM_DISK_BYTES,
        }
        with (
            mock.patch.object(hardware, "list_disks", return_value=[disk]),
            mock.patch.object(
                hardware.os, "stat", return_value=SimpleNamespace(st_mode=stat.S_IFREG)
            ),
            self.assertRaisesRegex(protocol.InstallError, "not a block device"),
        ):
            hardware.resolve_selected_disk("/dev/test-disk")
        disk["size"] -= 1
        with (
            mock.patch.object(hardware, "list_disks", return_value=[disk]),
            self.assertRaisesRegex(protocol.InstallError, "at least 24 GiB"),
        ):
            hardware.resolve_selected_disk("/dev/test-disk")

    def test_disk_list_excludes_small_mounted_swap_and_held_disks(self):
        def disk(name, **values):
            return {
                "path": "/dev/" + name,
                "kname": name,
                "type": "disk",
                "size": 40 * 1024**3,
                "disk-seq": 1,
                **values,
            }

        devices = [
            disk("small", size=1024),
            disk(
                "mounted",
                children=[
                    {
                        "path": "/dev/mounted1",
                        "type": "part",
                        "mountpoints": ["/mnt/files"],
                    }
                ],
            ),
            disk("swap", children=[{"path": "/dev/swap1", "type": "part"}]),
            disk("held"),
            disk("mapped", children=[{"path": "/dev/dm-0", "type": "crypt"}]),
            disk("idle"),
        ]
        with (
            mock.patch.object(hardware, "block_devices", return_value=devices),
            mock.patch.object(hardware, "live_backing_devices", return_value=set()),
            mock.patch.object(hardware, "swap_devices", return_value={"/dev/swap1"}),
            mock.patch.object(
                hardware,
                "device_holders",
                side_effect=lambda node: ["dm-0"]
                if node["path"] == "/dev/held"
                else [],
            ),
        ):
            self.assertEqual(
                [disk["path"] for disk in hardware.list_disks()], ["/dev/idle"]
            )

    def test_missing_holder_inventory_fails_closed(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(constants, "SYS_BLOCK", Path(directory)),
        ):
            with self.assertRaises(OSError):
                hardware.disk_busy_reason(
                    {"path": "/dev/unavailable", "type": "disk"}, set()
                )

    def test_pre_erase_check_rejects_mounts_swap_and_holders(self):
        for kind in ("mount", "swap", "holder", "inspection"):
            node = {
                "path": "/dev/test",
                "type": "disk",
                "mountpoints": ["/mnt/files"] if kind == "mount" else [],
            }
            with (
                self.subTest(kind=kind),
                mock.patch.object(hardware, "assert_disk_identity", return_value=node),
                mock.patch.object(hardware, "live_backing_devices", return_value=set()),
                mock.patch.object(
                    hardware,
                    "swap_devices",
                    return_value={"/dev/test"} if kind == "swap" else set(),
                ),
                mock.patch.object(
                    hardware,
                    "device_holders",
                    return_value=["dm-0"] if kind == "holder" else [],
                    side_effect=OSError("sysfs unavailable")
                    if kind == "inspection"
                    else None,
                ),
            ):
                with self.assertRaises((protocol.InstallError, OSError)):
                    hardware.assert_disk_idle(self.disk())

    def test_identity_changes_are_rejected_before_erasure(self):
        for changed in (
            "device",
            "size",
            "serial",
            "read-only",
            "stable-path",
            "sequence",
        ):
            disk = self.disk()
            node = {
                "path": disk["path"],
                "type": "disk",
                "size": disk["size"],
                "serial": disk["serial"],
                "ro": False,
                "disk-seq": disk["disk_sequence"],
            }
            if changed == "sequence":
                node["disk-seq"] += 1
            elif changed == "size":
                node["size"] -= 1
            elif changed == "serial":
                node["serial"] = "replacement"
            elif changed == "read-only":
                node["ro"] = True
            elif changed == "stable-path":
                disk["stable_path"] = "/dev/replacement"
            with (
                self.subTest(changed=changed),
                mock.patch.object(
                    hardware.os,
                    "stat",
                    return_value=SimpleNamespace(
                        st_mode=stat.S_IFBLK,
                        st_rdev=999 if changed == "device" else 123,
                    ),
                ),
                mock.patch.object(hardware, "block_devices", return_value=[node]),
            ):
                with self.assertRaises(protocol.InstallError):
                    hardware.assert_disk_identity(disk)

    def test_busy_disk_and_production_fetch_failure_never_erase(self):
        for failure in ("busy", "fetch"):
            config = {
                "SOURCE_IMAGE": "source",
                "TARGET_IMAGE": "target",
                "BUILD_MODE": "production",
            }
            with (
                self.subTest(failure=failure),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as stack,
            ):
                for (module, name), value in {
                    (hardware, "requirements"): {"ok": True},
                    (hardware, "resolve_selected_disk"): self.disk(),
                    (images, "load_config"): config,
                    (images, "source_image_size"): 5 * 1024**3,
                }.items():
                    stack.enter_context(
                        mock.patch.object(module, name, return_value=value)
                    )
                stack.enter_context(
                    mock.patch.object(
                        constants, "STATE_ROOT", Path(directory) / "state"
                    )
                )
                stack.enter_context(mock.patch.object(protocol, "emit"))
                check = stack.enter_context(
                    mock.patch.object(
                        hardware,
                        "assert_disk_idle",
                        side_effect=protocol.InstallError("disk busy"),
                    )
                )
                commands = stack.enter_context(
                    mock.patch.object(
                        protocol,
                        "run",
                        side_effect=protocol.InstallError("fetch failed")
                        if failure == "fetch"
                        else None,
                    )
                )
                with self.assertRaises(protocol.InstallError):
                    backend.install("/dev/test", self.disk())
                self.assertFalse(
                    any(
                        call.args[0][0] in {"wipefs", "sgdisk", "cryptsetup"}
                        for call in commands.call_args_list
                    )
                )
                if failure == "fetch":
                    check.assert_not_called()

    def test_confirmation_mismatch_never_modifies_a_disk(self):
        # Same path, device number, size and empty serial: only the attachment
        # sequence distinguishes a replacement disk from the confirmed disk.
        for changed in (
            "disk_sequence",
            "serial",
            "size",
            "path",
            "stable_path",
            "missing-sequence",
            "invalid-sequence",
            "not-an-object",
        ):
            confirmed = {**self.disk(), "serial": ""}
            current = confirmed.copy()
            if changed == "disk_sequence":
                current[changed] += 1
            elif changed == "size":
                current[changed] += 1024
            elif changed in {"path", "stable_path", "serial"}:
                current[changed] = "replacement"
            elif changed == "missing-sequence":
                confirmed.pop("disk_sequence")
            elif changed == "invalid-sequence":
                confirmed["disk_sequence"] = True
            else:
                confirmed = None
            with (
                self.subTest(changed=changed),
                mock.patch.object(hardware, "requirements", return_value={"ok": True}),
                mock.patch.object(
                    hardware, "resolve_selected_disk", return_value=current
                ),
                mock.patch.object(protocol, "run") as run,
                mock.patch.object(images, "load_config") as config,
            ):
                with self.assertRaisesRegex(
                    protocol.InstallError, "changed since confirmation"
                ):
                    backend.install("/dev/test", confirmed)
                run.assert_not_called()
                config.assert_not_called()

    def test_probe_reports_whether_tpm_enrollment_is_deferred(self):
        for layout in ("ostree", "sealed-composefs"):
            with (
                self.subTest(layout=layout),
                mock.patch("sys.argv", ["helper", "probe"]),
                mock.patch("os.geteuid", return_value=0),
                mock.patch.object(
                    images, "load_config", return_value={"BOOT_LAYOUT": layout}
                ),
                mock.patch.object(hardware, "requirements", return_value={"ok": True}),
                mock.patch.object(protocol, "emit") as emit,
            ):
                self.assertEqual(backend.main(), 0)
                emit.assert_called_once_with(
                    "requirements",
                    sealed_composefs=layout == "sealed-composefs",
                    ok=True,
                )

    def test_install_cli_requires_confirmed_identity(self):
        with (
            mock.patch("sys.argv", ["helper", "install", "--disk", "/dev/test"]),
            mock.patch("sys.stderr", io.StringIO()),
            mock.patch.object(backend, "install") as install,
        ):
            with self.assertRaises(SystemExit) as error:
                backend.main()
            self.assertEqual(error.exception.code, 2)
            install.assert_not_called()

    def test_missing_disk_sequence_fails_closed_during_listing(self):
        disk = {"path": "/dev/test", "type": "disk", "size": 40 * 1024**3}
        with (
            mock.patch.object(hardware, "block_devices", return_value=[disk]),
            mock.patch.object(hardware, "live_backing_devices", return_value=set()),
            mock.patch.object(hardware, "swap_devices", return_value=set()),
            mock.patch.object(hardware, "disk_busy_reason", return_value=None),
            self.assertRaisesRegex(protocol.InstallError, "sequence number"),
        ):
            hardware.list_disks()

    def test_previous_mapping_or_target_mount_blocks_new_disk_before_erasure(self):
        for busy in ("mapping", "mount", "submount", "symlink"):
            with (
                self.subTest(busy=busy),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as stack,
            ):
                target = Path(directory) / "target"
                if busy == "symlink":
                    target.symlink_to(Path(directory))
                for (module, name), value in {
                    (hardware, "requirements"): {"ok": True},
                    (hardware, "resolve_selected_disk"): self.disk(),
                    (images, "load_config"): {
                        "SOURCE_IMAGE": "test",
                        "TARGET_IMAGE": "test",
                    },
                    (images, "source_image_size"): 5 * 1024**3,
                    (hardware, "assert_disk_idle"): None,
                }.items():
                    stack.enter_context(
                        mock.patch.object(module, name, return_value=value)
                    )
                stack.enter_context(
                    mock.patch.object(
                        constants, "STATE_ROOT", Path(directory) / "state"
                    )
                )
                stack.enter_context(mock.patch.object(constants, "MOUNTPOINT", target))
                stack.enter_context(
                    mock.patch.object(
                        hardware.os.path, "lexists", return_value=busy == "mapping"
                    )
                )
                mounts = (
                    [target]
                    if busy == "mount"
                    else [target / "boot"]
                    if busy == "submount"
                    else []
                )
                stack.enter_context(
                    mock.patch.object(hardware, "mount_targets", return_value=mounts)
                )
                stack.enter_context(mock.patch.object(protocol, "emit"))
                commands = stack.enter_context(mock.patch.object(protocol, "run"))
                with self.assertRaises(protocol.InstallError):
                    backend.install("/dev/test", self.disk())
                commands.assert_not_called()

    def test_prepared_format_failure_explains_safe_disposition(self):
        for status in ("absent", "matching", "unknown"):
            with (
                self.subTest(status=status),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as stack,
            ):
                for (module, name), value in {
                    (hardware, "requirements"): {"ok": True},
                    (hardware, "resolve_selected_disk"): self.disk(),
                    (images, "load_config"): {
                        "SOURCE_IMAGE": "test",
                        "TARGET_IMAGE": "test",
                    },
                    (images, "source_image_size"): 5 * 1024**3,
                    (hardware, "assert_disk_idle"): None,
                    (hardware, "assert_workspace_idle"): None,
                    (recovery, "prepared_volume_status"): status,
                }.items():
                    stack.enter_context(
                        mock.patch.object(module, name, return_value=value)
                    )
                state_root = Path(directory) / "state"
                stack.enter_context(
                    mock.patch.object(constants, "STATE_ROOT", state_root)
                )
                stack.enter_context(
                    mock.patch.object(
                        hardware,
                        "partition_path",
                        side_effect=lambda disk, n: f"{disk}{n}",
                    )
                )
                stack.enter_context(mock.patch.object(protocol, "emit"))

                def command(argv, **kwargs):
                    if argv[:2] == ["cryptsetup", "luksFormat"]:
                        raise protocol.InstallError("format failed")
                    return SimpleNamespace(stdout="")

                stack.enter_context(
                    mock.patch.object(protocol, "run", side_effect=command)
                )
                with self.assertRaisesRegex(
                    protocol.InstallError, "format failed"
                ) as error:
                    backend.install("/dev/test", self.disk())
                work = state_root / "disk-123"
                self.assertTrue((work / "setup.key").exists())
                self.assertEqual(
                    json.loads((work / "state.json").read_text())["phase"], "prepared"
                )
                if status == "absent":
                    self.assertIn(
                        "discard-prepared --disk /dev/test", str(error.exception)
                    )
                    self.assertIn(
                        "restarting the live system is also safe", str(error.exception)
                    )
                else:
                    self.assertIn("Do not restart", str(error.exception))
                    self.assertIn("recover --disk /dev/test", str(error.exception))

    def test_discard_prepared_requires_error_free_absence_probes(self):
        for condition in (
            "absent",
            "matching",
            "mismatched",
            "uuid-error",
            "isLuks-error",
            "blkid-error",
            "read-error",
            "signature",
        ):
            with (
                self.subTest(condition=condition),
                self.retained_state("prepared") as (work, state, stack),
            ):
                stack.enter_context(
                    mock.patch.object(hardware, "assert_workspace_idle")
                )
                probes = []

                def probe(argv, **kwargs):
                    probes.append(argv)
                    if argv[1] == "luksUUID":
                        if condition in {"matching", "mismatched"}:
                            return SimpleNamespace(
                                returncode=0,
                                stdout=state["luks_uuid"]
                                if condition == "matching"
                                else "other-uuid",
                                stderr="",
                            )
                        return SimpleNamespace(
                            returncode=4 if condition == "uuid-error" else 1,
                            stdout="",
                            stderr="I/O error" if condition == "uuid-error" else "",
                        )
                    if argv[1] == "isLuks":
                        return SimpleNamespace(
                            returncode=1,
                            stdout="",
                            stderr="I/O error" if condition == "isLuks-error" else "",
                        )
                    return SimpleNamespace(
                        returncode=0 if condition == "signature" else 2,
                        stdout="TYPE=crypto_LUKS" if condition == "signature" else "",
                        stderr="I/O error" if condition == "blkid-error" else "",
                    )

                stack.enter_context(
                    mock.patch.object(recovery.subprocess, "run", side_effect=probe)
                )
                readable = stack.enter_context(
                    mock.patch.object(
                        recovery,
                        "assert_partition_readable",
                        side_effect=OSError("I/O error")
                        if condition == "read-error"
                        else None,
                    )
                )
                emit = stack.enter_context(mock.patch.object(protocol, "emit"))
                if condition == "absent":
                    recovery.discard_prepared("/dev/test")
                    readable.assert_called_once_with("/dev/test3")
                    self.assertFalse(work.exists())
                    emit.assert_called_once()
                    self.assertEqual(emit.call_args.args[0], "discarded")
                else:
                    with self.assertRaisesRegex(protocol.InstallError, "Cannot prove"):
                        recovery.discard_prepared("/dev/test")
                    self.assertTrue((work / "setup.key").exists())
                    emit.assert_not_called()
                self.assertFalse(
                    any(
                        argv[0] in {"wipefs", "sgdisk"}
                        or argv[1] in {"luksFormat", "luksRemoveKey"}
                        for argv in probes
                    )
                )

    def test_discard_refuses_an_encrypted_attempt(self):
        with self.retained_state("encrypted") as (work, state, stack):
            probes = stack.enter_context(
                mock.patch.object(recovery, "prepared_volume_status")
            )
            with self.assertRaisesRegex(protocol.InstallError, "Use recover or resume"):
                recovery.discard_prepared("/dev/test")
            probes.assert_not_called()
            self.assertTrue((work / "setup.key").exists())

    def test_recovery_confirmation_accepts_only_expected_command(self):
        for line in ("\n", "yes\n", "confirm-recovery-now\n"):
            with (
                self.subTest(line=line),
                mock.patch.object(recovery.sys, "stdin", io.StringIO(line)),
            ):
                with self.assertRaisesRegex(
                    protocol.InstallError, "temporary key was retained"
                ):
                    recovery.wait_for_confirmation()
        with mock.patch.object(
            recovery.sys, "stdin", io.StringIO("confirm-recovery\n")
        ):
            recovery.wait_for_confirmation()

    def test_failed_tpm_probe_reports_unavailable(self):
        with (
            mock.patch.object(hardware.Path, "exists", return_value=True),
            mock.patch.object(
                protocol, "run", side_effect=protocol.InstallError("probe failed")
            ),
        ):
            self.assertFalse(hardware.tpm_available())

    def test_memory_inventory_requires_a_positive_memtotal_in_kib(self):
        for value in (
            "",
            "MemAvailable: 1000000 kB",
            "MemTotal: 0 kB",
            "MemTotal: -1 kB",
            "MemTotal: unknown kB",
            "MemTotal: 3072 MB",
        ):
            with (
                self.subTest(value=value),
                mock.patch.object(hardware.Path, "read_text", return_value=value),
            ):
                with self.assertRaisesRegex(
                    protocol.InstallError, "usable system memory"
                ):
                    hardware.memory_bytes()
        with mock.patch.object(
            hardware.Path, "read_text", return_value="MemTotal:       2875476 kB\n"
        ):
            self.assertEqual(hardware.memory_bytes(), 2875476 * 1024)

    def test_memory_cutoffs_cover_measured_guests_and_exact_boundaries(self):
        cases = [
            (2425688 * 1024, False, False),  # tested 2.5 GiB guest
            (2875476 * 1024, True, False),  # tested 3 GiB guest
            (3907680 * 1024, True, True),  # tested 4 GiB guest
            (constants.MINIMUM_MEMORY_BYTES - 1, False, False),
            (constants.MINIMUM_MEMORY_BYTES, True, False),
            (constants.RECOMMENDED_MEMORY_BYTES - 1, True, False),
            (constants.RECOMMENDED_MEMORY_BYTES, True, True),
        ]
        for memory, allowed, recommended in cases:
            with (
                self.subTest(memory=memory),
                mock.patch.object(hardware, "memory_bytes", return_value=memory),
                mock.patch.object(
                    hardware.os, "uname", return_value=SimpleNamespace(machine="x86_64")
                ),
                mock.patch.object(hardware.Path, "is_dir", return_value=True),
                mock.patch.object(hardware, "secure_boot_enabled", return_value=True),
                mock.patch.object(hardware, "tpm_available", return_value=True),
            ):
                result = hardware.requirements()
            self.assertEqual(result["memory_bytes"], memory)
            self.assertEqual(result["memory_ok"], allowed)
            self.assertEqual(result["memory_recommended"], recommended)
            self.assertEqual(result["ok"], allowed)

    def test_low_memory_stops_before_disk_selection_or_modification(self):
        with (
            mock.patch.object(
                hardware,
                "requirements",
                return_value={
                    "ok": False,
                    "memory_ok": False,
                    "memory_bytes": 2425688 * 1024,
                },
            ),
            mock.patch.object(hardware, "resolve_selected_disk") as select,
            mock.patch.object(protocol, "run") as run,
        ):
            with self.assertRaisesRegex(
                protocol.InstallError, "at least 3 GiB of RAM; 4 GiB is recommended"
            ):
                backend.install("/dev/test", self.disk())
            select.assert_not_called()
            run.assert_not_called()

    def test_install_checks_cleanup_before_completing(self):
        cases = [
            (None, "development", False),
            (None, "production", False),
            (None, "production", True),
            (None, "sealed", False),
        ]
        cases.extend(
            (failure, "development", False)
            for failure in (
                "busy-root",
                "close",
                "bootc",
                "boot-mount",
                "scratch-space",
                "tpm",
                "recovery",
            )
        )
        for failure, mode, recovery_key_only in cases:
            with (
                self.subTest(
                    failure=failure, mode=mode, recovery_key_only=recovery_key_only
                ),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as stack,
            ):
                target = Path(directory) / "target"
                state_root = Path(directory) / "state"
                work = state_root / "disk-123"
                active_mounts = []
                mapping_open = False
                setup_key_present = True
                commands = []
                sealed = mode == "sealed"

                def command(argv, **kwargs):
                    nonlocal mapping_open, setup_key_present
                    commands.append(argv)
                    code, stderr = 0, ""
                    if argv[0] == "unshare":
                        self.assertEqual(
                            argv[:9],
                            [
                                "unshare",
                                "--mount",
                                "--pid",
                                "--fork",
                                "--kill-child=SIGKILL",
                                "--mount-proc",
                                "--propagation",
                                "private",
                                "--",
                            ],
                        )
                        scratch = Path(argv[argv.index("mertensia-bootc") + 1])
                        self.assertEqual(scratch.parent, target)
                        (scratch / "partial-blob").write_text("temporary image data")
                        if failure == "bootc":
                            code, stderr = 1, "deployment failed"
                    elif argv[0] == "mount":
                        if failure == "boot-mount" and argv[-1] == str(target / "boot"):
                            code, stderr = 32, "boot mount failed"
                        else:
                            active_mounts.append(argv[-1])
                    elif argv[0] == "umount":
                        self.assertIn("--recursive", argv)
                        if failure == "busy-root" and argv[-1] == str(target):
                            code, stderr = 32, "target is busy"
                        else:
                            # Include unexpected deployment submounts, not only
                            # the three mount points the installer created.
                            active_mounts[:] = [
                                mount
                                for mount in active_mounts
                                if not Path(mount).is_relative_to(argv[-1])
                            ]
                    elif (
                        argv[:2] == ["cryptsetup", "open"]
                        and "--test-passphrase" not in argv
                    ):
                        mapping_open = True
                    elif argv[:2] == ["cryptsetup", "close"]:
                        self.assertTrue(mapping_open)
                        if active_mounts or failure == "close":
                            code, stderr = 5, "Device is still in use"
                        else:
                            mapping_open = False
                    elif "--token-only" in argv:
                        self.assertEqual(active_mounts, [])
                        self.assertFalse(mapping_open)
                        self.assertIn("--test-passphrase", argv)
                        self.assertEqual(
                            argv[argv.index("--token-type") + 1], "systemd-tpm2"
                        )
                        self.assertNotIn("--key-file", argv)
                        if failure == "tpm":
                            code, stderr = 1, "TPM verification failed"
                    elif "--test-passphrase" in argv and "--key-file" in argv:
                        self.assertIn("--disable-external-tokens", argv)
                        if str(work / "setup.key") in argv:
                            code = 0 if setup_key_present else 2
                        elif failure == "recovery":
                            code, stderr = 2, "recovery verification failed"
                    elif argv[:2] == ["cryptsetup", "luksRemoveKey"]:
                        setup_key_present = False
                    return SimpleNamespace(
                        stdout="test-uuid", returncode=code, stderr=stderr
                    )

                def configure(*args):
                    self.assertEqual(list(target.glob(".mertensia-install-*")), [])
                    active_mounts.append(
                        str(target / "ostree/deploy/default/deploy/test.0/sys")
                    )

                def emit(event, **kwargs):
                    if event == "complete":
                        self.assertFalse(mapping_open)
                        self.assertEqual(active_mounts, [])
                        self.assertFalse(work.exists())

                for (module, name), value in {
                    (hardware, "requirements"): {"ok": True},
                    (hardware, "resolve_selected_disk"): self.disk(),
                    (images, "load_config"): {
                        "SOURCE_IMAGE": "test",
                        "TARGET_IMAGE": "test",
                        "BUILD_MODE": "development" if sealed else mode,
                        "BOOT_LAYOUT": "sealed-composefs" if sealed else "ostree",
                    },
                    (images, "check_sealed_source"): b"test certificate",
                    (images, "source_image_size"): 5 * 1024**3,
                    (recovery, "wait_for_confirmation"): None,
                    (hardware, "assert_disk_idle"): None,
                    (hardware, "assert_workspace_idle"): None,
                }.items():
                    stack.enter_context(
                        mock.patch.object(module, name, return_value=value)
                    )
                configure_system = stack.enter_context(
                    mock.patch.object(
                        images, "configure_installed_system", side_effect=configure
                    )
                )
                install_shim = stack.enter_context(
                    mock.patch.object(images, "install_shim")
                )
                stack.enter_context(
                    mock.patch.object(images.Path, "is_mount", return_value=True)
                )
                stack.enter_context(
                    mock.patch.object(
                        images.shutil,
                        "disk_usage",
                        return_value=SimpleNamespace(
                            free=0 if failure == "scratch-space" else 40 * 1024**3,
                        ),
                    )
                )
                stack.enter_context(mock.patch.object(constants, "MOUNTPOINT", target))
                stack.enter_context(
                    mock.patch.object(constants, "STATE_ROOT", state_root)
                )
                stack.enter_context(
                    mock.patch.object(recovery.uuid, "uuid4", return_value="test-uuid")
                )
                stack.enter_context(
                    mock.patch.object(
                        hardware,
                        "partition_path",
                        side_effect=lambda disk, n: f"{disk}{n}",
                    )
                )
                # Exercise the real checked command wrapper, including cleanup
                # exit codes; raw subprocess probes share this same mock.
                stack.enter_context(
                    mock.patch.object(protocol.subprocess, "run", side_effect=command)
                )
                events = stack.enter_context(
                    mock.patch.object(protocol, "emit", side_effect=emit)
                )

                if failure:
                    with self.assertRaises(protocol.InstallError) as error:
                        backend.install("/dev/test", self.disk())
                    self.assertIn("Recovery state retained", str(error.exception))
                    self.assertTrue((work / "setup.key").exists())
                    self.assertTrue((work / "recovery.key").exists())
                    self.assertFalse(
                        any(
                            call.args[0] == "complete" for call in events.call_args_list
                        )
                    )
                    if failure in {"busy-root", "close"}:
                        self.assertIn("Device is still in use", str(error.exception))
                    if failure not in {"bootc", "boot-mount", "scratch-space"}:
                        self.assertEqual(
                            json.loads((work / "state.json").read_text())["phase"],
                            "installed",
                        )
                else:
                    backend.install(
                        "/dev/test", self.disk(), recovery_key_only=recovery_key_only
                    )
                    self.assertEqual(
                        sum(
                            call.args[0] == "complete" for call in events.call_args_list
                        ),
                        1,
                    )
                    self.assertEqual(
                        sum("--token-only" in argv for argv in commands),
                        int(not (recovery_key_only or sealed)),
                    )
                    self.assertEqual(
                        sum(argv[0] == "systemd-cryptenroll" for argv in commands),
                        int(not (recovery_key_only or sealed)),
                    )
                    self.assertLess(
                        commands.index(["cryptsetup", "close", constants.MAPPER_NAME]),
                        next(
                            i
                            for i, argv in enumerate(commands)
                            if "--test-passphrase" in argv
                        ),
                    )
                self.assertFalse(
                    any(argv[0] == "systemd-cryptsetup" for argv in commands)
                )
                root_format = next(
                    argv
                    for argv in commands
                    if argv[0] == "mkfs.ext4"
                    and argv[-1] == "/dev/mapper/" + constants.MAPPER_NAME
                )
                self.assertEqual(root_format[root_format.index("-O") + 1], "verity")
                if sealed:
                    self.assertTrue(
                        any("--typecode=2:8304" in argv for argv in commands)
                    )
                    configure_system.assert_not_called()
                    install_shim.assert_called_once_with(
                        "/dev/test1", b"test certificate", "test"
                    )
                else:
                    boot_format = next(
                        argv
                        for argv in commands
                        if argv[0] == "mkfs.ext4" and argv[-1] == "/dev/test2"
                    )
                    self.assertNotIn("-O", boot_format)
                if failure not in {"boot-mount", "scratch-space"}:
                    bootc = next(argv for argv in commands if argv[0] == "unshare")
                    if sealed:
                        self.assertIn("--composefs-backend", bootc)
                        self.assertNotIn("--karg", bootc)
                        self.assertEqual(
                            bootc[bootc.index("--root-mount-spec") + 1], ""
                        )
                    else:
                        self.assertIn(
                            "rd.luks.name=test-uuid=" + constants.MAPPER_NAME, bootc
                        )
                    if mode == "production":
                        self.assertIn("--enforce-container-sigpolicy", bootc)
                        self.assertIn("--run-fetch-check", bootc)
                        self.assertNotIn("--skip-fetch-check", bootc)
                        self.assertLess(
                            next(
                                i
                                for i, argv in enumerate(commands)
                                if argv[0] == "skopeo"
                            ),
                            next(
                                i
                                for i, argv in enumerate(commands)
                                if argv[0] == "wipefs"
                            ),
                        )
                    else:
                        self.assertIn("--skip-fetch-check", bootc)
                self.assertEqual(
                    active_mounts,
                    [
                        str(target),
                        str(target / "ostree/deploy/default/deploy/test.0/sys"),
                    ]
                    if failure == "busy-root"
                    else [],
                )
                self.assertEqual(mapping_open, failure in {"busy-root", "close"})
                self.assertEqual(list(target.glob(".mertensia-install-*")), [])

    def test_setup_key_removal_check_rejects_token_unlock_and_other_errors(self):
        for code in (0, 1, 2, 3, 4, 5, -9):
            with (
                self.subTest(code=code),
                mock.patch.object(
                    recovery.subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=code, stderr="diagnostic"),
                ) as run,
            ):
                if code == 2:
                    recovery.verify_setup_key_removed(
                        "/dev/test3", Path("/run/setup.key")
                    )
                else:
                    with self.assertRaises(protocol.InstallError) as error:
                        recovery.verify_setup_key_removed(
                            "/dev/test3", Path("/run/setup.key")
                        )
                    if code != 0:
                        self.assertIn("diagnostic", str(error.exception))
                argv = run.call_args.args[0]
                self.assertIn("--disable-external-tokens", argv)
                self.assertEqual(argv[argv.index("--key-file") + 1], "/run/setup.key")
                self.assertNotIn("--token-only", argv)

    def test_finalization_faults_preserve_private_keys_and_can_resume(self):
        for fault in ("confirmation", "remove", "verify", "sync"):
            with (
                self.subTest(fault=fault),
                self.retained_state() as (work, state, stack),
            ):
                stack.enter_context(mock.patch.object(protocol, "emit"))
                stack.enter_context(
                    mock.patch.object(recovery, "verify_unlock_methods")
                )
                accepted = stack.enter_context(
                    mock.patch.object(recovery, "key_accepted", return_value=True)
                )
                verify = stack.enter_context(
                    mock.patch.object(
                        recovery,
                        "verify_setup_key_removed",
                        side_effect=protocol.InstallError("verification fault")
                        if fault == "verify"
                        else None,
                    )
                )
                confirm = stack.enter_context(
                    mock.patch.object(
                        recovery,
                        "wait_for_confirmation",
                        side_effect=protocol.InstallError("confirmation fault")
                        if fault == "confirmation"
                        else None,
                    )
                )

                def command(argv, **kwargs):
                    if (
                        fault == "remove"
                        and argv[:2] == ["cryptsetup", "luksRemoveKey"]
                    ) or (fault == "sync" and argv == ["sync"]):
                        raise protocol.InstallError("command fault")
                    return SimpleNamespace(stdout=state["luks_uuid"])

                commands = stack.enter_context(
                    mock.patch.object(protocol, "run", side_effect=command)
                )
                with self.assertRaises(protocol.InstallError):
                    recovery.finish_install(work, state)
                for name in ("setup.key", "recovery.key", "state.json"):
                    self.assertTrue((work / name).exists())
                    self.assertEqual(stat.S_IMODE((work / name).stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
                self.assertNotIn(
                    (work / "recovery.key").read_text(),
                    (work / "state.json").read_text(),
                )
                # Retry after a slot was removed must not attempt removal again.
                accepted.return_value = fault not in {"sync", "verify"}
                verify.side_effect = None
                confirm.side_effect = None
                commands.side_effect = lambda argv, **kwargs: SimpleNamespace(
                    stdout=state["luks_uuid"]
                )
                commands.reset_mock()
                recovery.resume("/dev/test")
                self.assertFalse(work.exists())
                if fault in {"sync", "verify"}:
                    self.assertFalse(
                        any(
                            call.args[0][:2] == ["cryptsetup", "luksRemoveKey"]
                            for call in commands.call_args_list
                        )
                    )
                self.assertFalse(
                    any(
                        call.args[0][0]
                        in {"wipefs", "sgdisk", "mkfs.ext4", "mkfs.fat", "bootc"}
                        for call in commands.call_args_list
                    )
                )

    def test_resume_rejects_wrong_uuid_or_disk_without_exposing_keys(self):
        for mismatch in ("uuid", "disk", "boot", "permissions", "symlink"):
            with (
                self.subTest(mismatch=mismatch),
                self.retained_state() as (work, state, stack),
            ):
                key = (work / "recovery.key").read_text()
                if mismatch == "disk":
                    state["disk"]["path"] = "/dev/replacement"
                elif mismatch == "boot":
                    state["boot_id"] = "other-boot"
                recovery.save_state(work, state)
                if mismatch == "permissions":
                    (work / "setup.key").chmod(0o644)
                elif mismatch == "symlink":
                    (work / "setup.key").unlink()
                    (work / "setup.key").symlink_to(work / "recovery.key")
                commands = stack.enter_context(
                    mock.patch.object(
                        protocol,
                        "run",
                        return_value=SimpleNamespace(
                            stdout="replacement-uuid"
                            if mismatch == "uuid"
                            else state["luks_uuid"]
                        ),
                    )
                )
                emit = stack.enter_context(mock.patch.object(protocol, "emit"))
                with self.assertRaises(protocol.InstallError) as error:
                    recovery.resume("/dev/test")
                self.assertNotIn(key, str(error.exception))
                emit.assert_not_called()
                self.assertFalse(
                    any(
                        call.args[0][:2] == ["cryptsetup", "luksRemoveKey"]
                        for call in commands.call_args_list
                    )
                )

    def test_recover_early_failure_enrolls_key_then_requires_saved_confirmation(self):
        with self.retained_state("encrypted") as (work, state, stack):
            commands = stack.enter_context(
                mock.patch.object(
                    protocol,
                    "run",
                    return_value=SimpleNamespace(stdout=state["luks_uuid"]),
                )
            )
            stack.enter_context(
                mock.patch.object(
                    recovery, "key_accepted", side_effect=[False, True, True]
                )
            )
            stack.enter_context(mock.patch.object(recovery, "verify_setup_key_removed"))
            confirm = stack.enter_context(
                mock.patch.object(recovery, "wait_for_confirmation")
            )
            emit = stack.enter_context(mock.patch.object(protocol, "emit"))
            recovery.resume("/dev/test", recovery_only=True)
            confirm.assert_called_once()
            self.assertTrue(
                any(
                    call.args[0][:2] == ["cryptsetup", "luksAddKey"]
                    for call in commands.call_args_list
                )
            )
            self.assertTrue(
                any(call.args[0] == "recovery-key" for call in emit.call_args_list)
            )
            self.assertFalse(
                any(call.args[0] == "complete" for call in emit.call_args_list)
            )
            self.assertFalse(work.exists())

    def test_resume_incomplete_deployment_does_not_finalize_it(self):
        with self.retained_state("encrypted") as (work, state, stack):
            stack.enter_context(
                mock.patch.object(
                    protocol,
                    "run",
                    return_value=SimpleNamespace(stdout=state["luks_uuid"]),
                )
            )
            finish = stack.enter_context(mock.patch.object(recovery, "finish_install"))
            with self.assertRaisesRegex(
                protocol.InstallError, "deployment is incomplete"
            ):
                recovery.resume("/dev/test")
            finish.assert_not_called()
            self.assertTrue((work / "setup.key").exists())

    def test_resume_preserves_recovery_only_mode(self):
        with self.retained_state(recovery_key_only=True) as (work, state, stack):
            stack.enter_context(
                mock.patch.object(
                    protocol,
                    "run",
                    return_value=SimpleNamespace(stdout=state["luks_uuid"]),
                )
            )
            finish = stack.enter_context(mock.patch.object(recovery, "finish_install"))
            recovery.resume("/dev/test")
            finish.assert_called_once_with(work, state)
            self.assertIs(finish.call_args.args[1]["recovery_key_only"], True)

    def test_parallel_installer_operation_is_rejected(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(constants, "STATE_ROOT", Path(directory) / "state"),
        ):
            with (
                recovery.installer_lock(),
                self.assertRaisesRegex(protocol.InstallError, "still running"),
            ):
                with recovery.installer_lock():
                    self.fail("lock was acquired twice")

    def test_live_isos_request_selinux_enforcement(self):
        for path in ("installer/config/iso.yaml", "tests/integration/iso.yaml"):
            with self.subTest(path=path):
                config = (ROOT / path).read_text(encoding="utf-8").lower()
                self.assertIn("enforcing=1", config)
                self.assertNotIn("enforcing=0", config)
                self.assertNotIn("selinux=0", config)

    def test_live_image_disables_gnome_tour(self):
        containerfile = (ROOT / "scripts/configure-installer.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("/usr/share/applications/org.gnome.Tour.desktop", containerfile)
        self.assertIn(
            "/usr/share/dbus-1/services/org.gnome.Tour.service", containerfile
        )

    def test_recovery_key_is_high_entropy_grouped_text(self):
        keys = {recovery.recovery_key() for _ in range(20)}
        self.assertEqual(len(keys), 20)
        self.assertTrue(all(constants.RECOVERY_PATTERN.fullmatch(key) for key in keys))

    def test_load_config(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "install.conf"
            config.write_text(
                "SOURCE_IMAGE=localhost/test:base\n"
                "TARGET_IMAGE=ghcr.io/example/test:latest\n",
                encoding="utf-8",
            )
            self.assertEqual(
                images.load_config(config),
                {
                    "SOURCE_IMAGE": "localhost/test:base",
                    "TARGET_IMAGE": "ghcr.io/example/test:latest",
                },
            )

    def test_load_config_rejects_missing_values(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "install.conf"
            config.write_text("SOURCE_IMAGE=test\n", encoding="utf-8")
            with self.assertRaises(protocol.InstallError):
                images.load_config(config)

    def test_production_config_requires_exact_repository_and_a_release_payload(self):
        digest = "a" * 64
        valid_source = constants.IMAGE_REPOSITORY + "@sha256:" + digest
        valid_target = constants.IMAGE_REPOSITORY + ":latest"
        embedded_source = "localhost/mertensiaos:iso-sha256-" + digest
        for mode, source, target, valid in (
            ("production", valid_source, valid_target, True),
            ("production", valid_source, valid_source, True),
            ("production", embedded_source, valid_target, True),
            ("production", "localhost/mertensiaos:base", valid_target, False),
            ("production", embedded_source[:-1], valid_target, False),
            ("production", embedded_source, embedded_source, False),
            ("production", valid_target, valid_target, False),
            ("production", valid_source, "ghcr.io/attacker/mertensiaos:latest", False),
            (
                "production",
                valid_source,
                constants.IMAGE_REPOSITORY + "-other:latest",
                False,
            ),
            ("production", valid_source, "", False),
            ("invalid", valid_source, valid_target, False),
        ):
            with (
                self.subTest(mode=mode, source=source, target=target),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "install.conf"
                path.write_text(
                    f"BUILD_MODE={mode}\nSOURCE_IMAGE={source}\nTARGET_IMAGE={target}\n"
                )
                if valid:
                    self.assertEqual(images.load_config(path)["SOURCE_IMAGE"], source)
                else:
                    with self.assertRaises(protocol.InstallError):
                        images.load_config(path)

    def test_root_fstab_entry_is_removed_but_boot_is_kept(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "etc").mkdir()
            (root / "etc/fstab").write_text(
                "UUID=root / ext4 defaults 0 1\nUUID=boot /boot ext4 defaults 0 2\n",
                encoding="utf-8",
            )
            images.remove_root_fstab_entry(root)
            result = (root / "etc/fstab").read_text(encoding="utf-8")
            self.assertNotIn("UUID=root", result)
            self.assertIn("UUID=boot", result)

    def test_configuration_updates_deployment_not_physical_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            deployment = root / "ostree/deploy/default/deploy/checksum.0"
            (deployment / "etc").mkdir(parents=True)
            fstab = "UUID=root / ext4 defaults 0 1\nUUID=boot /boot ext4 defaults 0 2\n"
            (deployment / "etc/fstab").write_text(fstab)
            (root / "etc").mkdir()
            (root / "etc/fstab").write_text(fstab)
            with mock.patch.object(
                protocol,
                "run",
                return_value=SimpleNamespace(stdout=str(deployment) + "\n"),
            ) as run:
                images.configure_installed_system(root, "luks-test-uuid")
            run.assert_called_once_with(
                ["ostree", "admin", "--sysroot=" + str(root), "--print-current-dir"],
                capture=True,
            )
            self.assertEqual(
                (deployment / "etc/fstab").read_text(),
                "UUID=boot /boot ext4 defaults 0 2\n",
            )
            self.assertEqual(
                (deployment / "etc/crypttab").read_text(),
                "mertensia-root UUID=luks-test-uuid none tpm2-device=auto,x-initrd.attach\n",
            )
            self.assertEqual((root / "etc/fstab").read_text(), fstab)
            self.assertFalse((root / "etc/crypttab").exists())
            self.assertFalse((root / "var").exists())

    def test_configuration_rejects_missing_or_external_deployment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for output in ("", "ostree/deploy/default", str(root.parent)):
                with (
                    self.subTest(output=output),
                    mock.patch.object(
                        protocol, "run", return_value=SimpleNamespace(stdout=output)
                    ),
                    self.assertRaises(protocol.InstallError),
                ):
                    images.configure_installed_system(root, "luks-test-uuid")
            self.assertFalse((root / "etc").exists())


if __name__ == "__main__":
    unittest.main()
