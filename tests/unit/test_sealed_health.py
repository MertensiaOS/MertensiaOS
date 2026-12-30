"""Sealed health, ESP refresh and update trust checks with no host writes."""

import base64
import hashlib
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from mertensia.boot_health import backend as health, origin, sealed
from mertensia.updates import backend as updates


def deployment(char):
    return {
        "image": {"imageDigest": "sha256:" + char * 64},
        "composefs": {"missingVerityAllowed": False},
    }


class SealedTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "state"
        self.event = self.root / "event"
        (self.root / "mok.der").write_bytes(b"certificate")
        (self.root / "pcr.pem").write_bytes(b"policy key")
        for module, key, value in (
            (sealed, "STATE", self.state),
            (sealed, "BOOT_COUNT", self.root / "counter"),
            (health, "EVENT", self.event),
            (health, "TRUST", self.root),
            (updates, "TRUST", self.root),
        ):
            patch = mock.patch.object(module, key, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_restore_only_exact_verified_origin(self):
        verity = "a" * 128
        digest = "sha256:" + "b" * 64
        ref = "registry.example/fixture:next"
        path = self.root / "state/deploy" / verity / (verity + ".origin")
        path.parent.mkdir(parents=True)
        text = f"[origin]\ncontainer-image-reference = ostree-unverified-image:docker://{ref}\n\n[image]\nmanifest_digest = {digest}\n"
        for invalid in (
            text.replace(ref, ref + "2"),
            text.replace(digest, "sha256:" + "c" * 64),
            text + text,
        ):
            path.write_text(invalid)
            with self.assertRaises(ValueError):
                origin.require_signed_origin(self.root, verity, ref, digest)
            self.assertEqual(path.read_text(), invalid)
        path.write_text(text)
        path.chmod(0o600)
        for _ in range(2):
            origin.require_signed_origin(self.root, verity, ref, digest)
        self.assertEqual(
            path.read_text(),
            text.replace("ostree-unverified-image", "ostree-image-signed"),
        )
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_slow_bootc_status_has_a_bounded_budget_and_fails_before_confirmation(self):
        self.state.write_text(json.dumps({"healthy": sealed.digest(deployment("a"))}))
        previous = self.state.read_bytes()
        with (
            mock.patch.object(health.subprocess, "run") as run,
            mock.patch.object(health, "check_desktop") as check,
            mock.patch.object(sealed, "confirm_trial") as confirm,
        ):
            run.side_effect = subprocess.TimeoutExpired("bootc", 20, output="private")
            with self.assertRaisesRegex(
                health.HealthError, "^bootc timed out after 20s$"
            ):
                sealed.accept_boot()
            run.assert_called_once_with(
                ["bootc", "status", "--json"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            check.assert_not_called()
            confirm.assert_not_called()
        self.assertEqual(self.state.read_bytes(), previous)
        self.assertFalse(self.event.exists())

    def test_rollback_only_once_and_confirm_recovery(self):
        original, candidate = deployment("a"), deployment("b")
        status = {"booted": original}
        with (
            mock.patch.object(
                health,
                "command",
                side_effect=lambda *_, **kw: json.dumps({"status": status}),
            ),
            mock.patch.object(health, "check_desktop") as check,
            mock.patch.object(sealed, "system_esp", return_value=self.root) as refresh,
            mock.patch.object(sealed.subprocess, "run") as run,
        ):
            sealed.accept_boot()
            check.side_effect = health.HealthError("desktop failed")
            for rollback in (None, deployment("c")):
                status.update(booted=candidate, rollback=rollback)
                with self.assertRaises(health.HealthError):
                    sealed.accept_boot()
                run.assert_not_called()
            status["rollback"] = original
            for _ in range(2):
                with self.assertRaises(health.HealthError):
                    sealed.accept_boot()
            self.assertEqual(
                [call.args[0] for call in run.call_args_list],
                [["bootc", "rollback"], ["systemctl", "--no-block", "reboot"]],
            )
            self.assertFalse(self.event.exists())
            refresh.assert_called_once()
            status.update(booted=original, rollback=candidate)
            # Even if the restored desktop is broken, never reboot back to
            # the failed candidate or report a successful recovery.
            with self.assertRaises(health.HealthError):
                sealed.accept_boot()
            self.assertEqual(run.call_count, 2)
            self.assertFalse(self.event.exists())
            check.side_effect = None
            sealed.accept_boot()
            self.assertEqual(
                json.loads(self.event.read_text())["restored_image_digest"],
                sealed.digest(original),
            )
            self.assertNotIn("pending", json.loads(self.state.read_text()))

    def test_failed_confirmation_preserves_last_healthy_digest(self):
        status = {"booted": deployment("b")}
        previous = {
            "healthy": sealed.digest(deployment("a")),
            "trial": sealed.digest(status["booted"]),
        }
        self.state.write_text(json.dumps(previous))
        entries = self.root / "loader/entries"
        entries.mkdir(parents=True)
        entry = entries / "bootc_trial+2-1.conf"
        verity = "b" * 128
        status["booted"]["composefs"]["verity"] = verity
        entry.write_text(f"uki /EFI/Linux/bootc/bootc_composefs-{verity}.efi\n")
        with (
            mock.patch.object(
                health, "command", return_value=json.dumps({"status": status})
            ),
            mock.patch.object(health, "check_desktop"),
            mock.patch.object(sealed, "system_esp", return_value=self.root) as refresh,
            mock.patch.object(sealed.subprocess, "run") as run,
        ):
            refresh.side_effect = health.HealthError("ESP unavailable")
            with self.assertRaises(health.HealthError):
                sealed.accept_boot()
            run.assert_not_called()
            refresh.side_effect = None
            with self.assertRaisesRegex(health.HealthError, "Missing boot counter"):
                sealed.accept_boot()
            self.assertEqual(json.loads(self.state.read_text()), previous)
            sealed.BOOT_COUNT.touch()
            run.side_effect = subprocess.CalledProcessError(1, "systemd-bless-boot")
            with self.assertRaises(subprocess.CalledProcessError):
                sealed.accept_boot()
            run.assert_called_once_with(
                ["/usr/lib/systemd/systemd-bless-boot", "good"], check=True, timeout=20
            )
            self.assertEqual(json.loads(self.state.read_text()), previous)
            run.side_effect = None
            with self.assertRaisesRegex(health.HealthError, "not cleared"):
                sealed.accept_boot()
            self.assertEqual(json.loads(self.state.read_text()), previous)
            run.side_effect = lambda *a, **k: entry.rename(entries / "bootc_trial.conf")
            sealed.accept_boot()
            self.assertEqual(
                json.loads(self.state.read_text()), {"healthy": previous["trial"]}
            )

    def test_trial_boot_counter_only_for_matching_uki(self):
        entries = self.root / "loader/entries.staged"
        entries.mkdir(parents=True)
        status = {"booted": deployment("a"), "staged": deployment("b")}
        for key, priority, char in (("booted", 1, "a"), ("staged", 0, "b")):
            verity = char * 128
            status[key]["composefs"]["verity"] = verity
            (entries / f"bootc_{key}.conf").write_text(
                f"sort-key bootc-fedora-{priority}\nuki /EFI/Linux/bootc/bootc_composefs-{verity}.efi\n"
            )
        with mock.patch.object(sealed, "system_esp", return_value=self.root):
            status["staged"]["composefs"]["verity"] = "c" * 128
            with self.assertRaises(health.HealthError):
                sealed.arm_trial(status)
            self.assertFalse(self.state.exists())
            status["staged"]["composefs"]["verity"] = "b" * 128
            sealed.arm_trial(status)
        self.assertTrue((entries / "bootc_booted.conf").exists())
        self.assertTrue((entries / "bootc_staged+3.conf").exists())
        self.assertEqual(
            json.loads(self.state.read_text())["trial"], sealed.digest(status["staged"])
        )

    def test_health_never_overwrites_shared_efi_chain(self):
        esp = self.root / "EFI/BOOT"
        esp.mkdir(parents=True)
        files = {
            esp / name: name.encode()
            for name in ("grubx64.efi", "mmx64.efi", "BOOTX64.EFI")
        }
        for path, data in files.items():
            path.write_bytes(data)
        with (
            mock.patch.object(
                health,
                "command",
                return_value=json.dumps({"status": {"booted": deployment("a")}}),
            ),
            mock.patch.object(health, "check_desktop"),
            mock.patch.object(sealed, "system_esp", return_value=self.root),
            mock.patch.object(
                health, "atomic_json", side_effect=OSError("interrupted")
            ),
        ):
            with self.assertRaises(OSError):
                sealed.accept_boot()
        self.assertEqual({p: p.read_bytes() for p in esp.iterdir()}, files)

    def test_update_must_keep_both_keys_and_sealed_layout(self):
        labels = {
            "io.github.mertensiaos.boot-layout": "sealed-composefs",
            "io.github.mertensiaos.mok-certificate": base64.b64encode(
                b"certificate"
            ).decode(),
            "io.github.mertensiaos.pcr-public-sha256": hashlib.sha256(
                b"policy key"
            ).hexdigest(),
        }
        with mock.patch.object(updates, "command") as query:
            query.return_value = json.dumps({"config": {"Labels": labels}})
            self.assertEqual(updates.release_order(deployment("a")), (0, 0))
            for key in labels:
                query.return_value = json.dumps(
                    {"config": {"Labels": labels | {key: "changed"}}}
                )
                with self.assertRaises(updates.UpdateError):
                    updates.release_order(deployment("a"))
