"""Exercise automatic staging policy without changing the host OS."""

import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from mertensia.boot_health import backend as health, notifier
from mertensia.updates import backend


DIGEST = "sha256:" + "a" * 64
DEPLOYMENT = {
    "image": {
        "image": {
            "image": "ghcr.io/mertensiaos/mertensiaos:latest",
            "transport": "registry",
            "signature": "containerPolicy",
        },
        "imageDigest": DIGEST,
    }
}


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name, value in (
            ("STATE", self.root / "updates"),
            ("STATUS", self.root / "updates/status.json"),
            ("EVENT", self.root / "recovery.json"),
            ("ACKNOWLEDGEMENT", self.root / "updates/acknowledgement.json"),
            ("BOOT_ID", self.root / "boot_id"),
        ):
            patch = mock.patch.object(backend, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        backend.BOOT_ID.write_text("boot-a\n")
        self.status = {"booted": copy.deepcopy(DEPLOYMENT), "staged": None}
        self.recovery = {
            "version": 1,
            "event_id": "rollback-boot-a",
            "restored_image_digest": DIGEST,
        }

    def test_status_allows_a_cold_bootc_query_to_finish_before_systemd_timeout(self):
        with mock.patch.object(
            backend, "command", return_value=json.dumps({"status": self.status})
        ) as query:
            self.assertEqual(backend.bootc_status(), self.status)
        unit = (
            Path(__file__).resolve().parents[2]
            / "system/config/systemd/mertensia-update-status.service"
        )
        deadline = next(
            line.split("=")[1]
            for line in unit.read_text().splitlines()
            if line.startswith("TimeoutStartSec=")
        )
        self.assertGreater(query.call_args.kwargs["timeout"], 15)
        self.assertLess(
            query.call_args.kwargs["timeout"], int(deadline.removesuffix("s"))
        )

    def test_sealed_alternate_registry_still_requires_verified_trial(self):
        reference = "registry.example/test-integration:next"
        self.status["booted"]["image"]["image"]["image"] = reference
        with (
            mock.patch.object(backend, "bootc_status", return_value=self.status),
            mock.patch.object(backend, "healthy_boot", return_value=True),
            mock.patch.object(backend, "unmetered_network", return_value=True),
            mock.patch.object(backend, "sealed_boot", return_value=True),
            mock.patch.object(
                backend, "stage_official", return_value=self.status
            ) as stage,
            mock.patch.object(backend, "bootc_upgrade") as unrestricted,
        ):
            backend.stage()
            stage.assert_called_once_with(self.status, reference)
            unrestricted.assert_not_called()

    def test_stages_integration_update_without_apply(self):
        self.status["booted"]["image"]["image"]["image"] = (
            "ghcr.io/example/mertensiaos-integration:next"
        )
        after = self.status | {"staged": copy.deepcopy(DEPLOYMENT)}
        with (
            mock.patch.object(
                backend, "bootc_status", side_effect=[self.status, after]
            ),
            mock.patch.object(backend, "healthy_boot", return_value=True),
            mock.patch.object(backend, "unmetered_network", return_value=True),
            mock.patch.object(
                backend.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0),
            ) as run,
        ):
            result = backend.stage()
        run.assert_called_once_with(["bootc", "upgrade"], timeout=3600, check=False)
        self.assertEqual(result["staged_digest"], DIGEST)
        self.assertEqual(result["boot_id"], "boot-a")
        self.assertEqual(backend.STATUS.stat().st_mode & 0o777, 0o644)

    def test_official_upgrade_verifies_locked_deployment_then_finalizes_without_refetching(
        self,
    ):
        staged = copy.deepcopy(DEPLOYMENT)
        staged["image"]["imageDigest"] = "sha256:" + "b" * 64
        downloaded = self.status | {"staged": staged | {"downloadOnly": True}}
        finalized = self.status | {"staged": staged}
        with (
            mock.patch.object(
                backend,
                "bootc_status",
                side_effect=[self.status, downloaded, finalized],
            ),
            mock.patch.object(backend, "healthy_boot", return_value=True),
            mock.patch.object(backend, "unmetered_network", return_value=True),
            mock.patch.object(backend, "release_order", side_effect=[(14, 1), (15, 1)]),
            mock.patch.object(backend, "bootc_upgrade") as upgrade,
        ):
            result = backend.stage()
        self.assertEqual(
            upgrade.call_args_list,
            [mock.call("--download-only"), mock.call("--from-downloaded")],
        )
        self.assertEqual(result["staged_digest"], staged["image"]["imageDigest"])
        self.assertEqual(
            backend.read_record(backend.STATE / "highest-release.json")["order"],
            [15, 1],
        )
        self.assertFalse((backend.STATE / "download-intent.json").exists())

    def test_official_replay_stays_locked_and_a_newer_download_can_replace_it(self):
        stale_digest = "sha256:" + "b" * 64
        staged = copy.deepcopy(DEPLOYMENT) | {"downloadOnly": True}
        staged["image"]["imageDigest"] = stale_digest
        downloaded = self.status | {"staged": staged}
        with (
            mock.patch.object(
                backend,
                "bootc_status",
                side_effect=[self.status, downloaded, downloaded],
            ),
            mock.patch.object(backend, "skip_reason", return_value=None),
            mock.patch.object(backend, "release_order", side_effect=[(14, 1), (13, 1)]),
            mock.patch.object(backend, "bootc_upgrade") as upgrade,
        ):
            with self.assertRaisesRegex(backend.UpdateError, "older or conflicting"):
                backend.stage()
        upgrade.assert_called_once_with("--download-only")
        self.assertTrue(backend.tracked_download(downloaded))
        self.assertIsNone(backend.read_record(backend.STATUS)["staged_digest"])
        replacement = copy.deepcopy(staged)
        replacement["image"]["imageDigest"] = "sha256:" + "c" * 64
        fresh = self.status | {"staged": replacement}
        finalized = self.status | {"staged": replacement | {"downloadOnly": False}}
        with (
            mock.patch.object(
                backend, "bootc_status", side_effect=[downloaded, fresh, finalized]
            ),
            mock.patch.object(backend, "healthy_boot", return_value=True),
            mock.patch.object(backend, "unmetered_network", return_value=True),
            mock.patch.object(backend, "release_order", side_effect=[(14, 1), (15, 1)]),
            mock.patch.object(backend, "bootc_upgrade") as upgrade,
        ):
            self.assertEqual(
                backend.stage()["staged_digest"], replacement["image"]["imageDigest"]
            )
        self.assertEqual(
            upgrade.call_args_list,
            [mock.call("--download-only"), mock.call("--from-downloaded")],
        )

    def test_release_order_cannot_be_reused_for_a_different_digest(self):
        different = copy.deepcopy(DEPLOYMENT)
        different["image"]["imageDigest"] = "sha256:" + "b" * 64
        with mock.patch.object(backend, "release_order", return_value=(14, 2)):
            backend.remember_release(DEPLOYMENT)
            backend.remember_release(DEPLOYMENT, candidate=True)
            with self.assertRaisesRegex(backend.UpdateError, "older or conflicting"):
                backend.remember_release(different, candidate=True)

    def test_release_order_uses_oci_metadata_from_ostree(self):
        from gi.repository import GLib

        entry = DEPLOYMENT | {"ostree": {"checksum": "a" * 64}}
        config = {
            "config": {
                "Labels": {backend.RELEASE_LABEL: "14.2", "other": "quoted ' text"}
            }
        }
        output = GLib.Variant("s", json.dumps(config)).print_(False)
        with mock.patch.object(backend, "command", return_value=output) as command:
            self.assertEqual(backend.release_order(entry), (14, 2))
        self.assertEqual(
            command.call_args.args[0][-2:],
            [
                "--print-metadata-key=ostree.container.image-config",
                "a" * 64,
            ],
        )

    def test_composefs_release_order_uses_verified_local_digest(self):
        entry = DEPLOYMENT | {"composefs": {"missingVerityAllowed": False}}
        output = json.dumps({"config": {"Labels": {backend.RELEASE_LABEL: "14.2"}}})
        with mock.patch.object(backend, "command", return_value=output) as command:
            self.assertEqual(backend.release_order(entry), (14, 2))
        command.assert_called_once_with(
            [
                "bootc",
                "internals",
                "cfs",
                "--system",
                "oci",
                "inspect",
                "--config",
                "@" + DIGEST,
            ]
        )

    def test_composefs_release_order_rejects_missing_or_optional_verity(self):
        for composefs in ({}, {"missingVerityAllowed": True}):
            entry = DEPLOYMENT | {"composefs": composefs}
            with (
                self.subTest(composefs=composefs),
                mock.patch.object(backend, "command") as command,
            ):
                with self.assertRaisesRegex(backend.UpdateError, "strict fs-verity"):
                    backend.release_order(entry)
                command.assert_not_called()

    def test_sealed_origin_repair_requires_matching_locked_download(self):
        reference = backend.official_reference(DEPLOYMENT)
        unsigned = copy.deepcopy(DEPLOYMENT)
        unsigned["downloadOnly"] = True
        unsigned["image"]["imageDigest"] = "sha256:" + "b" * 64
        del unsigned["image"]["image"]["signature"]
        changed = copy.deepcopy(unsigned)
        changed["image"]["imageDigest"] = "sha256:" + "c" * 64
        changed["image"]["image"]["signature"] = "containerPolicy"
        with (
            mock.patch.object(backend, "sealed_boot", return_value=True),
            mock.patch.object(backend, "remember_release"),
            mock.patch.object(backend, "bootc_upgrade") as upgrade,
            mock.patch.object(
                backend,
                "bootc_status",
                side_effect=[
                    self.status | {"staged": unsigned},
                    self.status | {"staged": changed},
                ],
            ),
            mock.patch("mertensia.boot_health.origin.set_staged_policy") as repair,
        ):
            with self.assertRaisesRegex(backend.UpdateError, "manifest changed"):
                backend.stage_official(self.status, reference)
            repair.assert_called_once_with(unsigned, reference)
            upgrade.assert_called_once_with("--download-only")

    def test_interrupted_sealed_download_requires_independent_authentication(self):
        reference = backend.official_reference(DEPLOYMENT)
        unsigned = copy.deepcopy(DEPLOYMENT) | {"downloadOnly": True}
        unsigned["image"]["imageDigest"] = "sha256:" + "b" * 64
        del unsigned["image"]["image"]["signature"]
        self.status["staged"] = unsigned
        with (
            mock.patch.object(backend, "sealed_boot", return_value=True),
            mock.patch.object(backend, "remember_release"),
            mock.patch.object(
                backend,
                "command",
                side_effect=backend.UpdateError("signature rejected"),
            ) as verify,
            mock.patch.object(backend, "bootc_upgrade") as upgrade,
            mock.patch("mertensia.boot_health.origin.set_staged_policy") as repair,
            mock.patch.object(backend, "healthy_boot", return_value=True),
            mock.patch.object(backend, "unmetered_network", return_value=True),
            mock.patch.object(backend, "TRIAL_GUARD", self.root / "guard"),
            mock.patch("mertensia.boot_health.sealed.arm_trial") as arm,
        ):
            self.assertIn("already staged", backend.skip_reason(self.status))
            backend.atomic_json(
                backend.STATE / "download-intent.json",
                backend.download_intent(DEPLOYMENT, reference),
            )
            self.assertIsNone(backend.skip_reason(self.status))
            with self.assertRaisesRegex(backend.UpdateError, "signature rejected"):
                backend.stage_official(self.status, reference)
            self.assertIn(
                "docker://ghcr.io/mertensiaos/mertensiaos@sha256:" + "b" * 64,
                verify.call_args.args[0],
            )
            repair.assert_not_called()
            upgrade.assert_not_called()
            verify.side_effect = None
            signed = copy.deepcopy(unsigned)
            signed["image"]["image"]["signature"] = "containerPolicy"
            with mock.patch.object(
                backend,
                "bootc_status",
                side_effect=[
                    self.status | {"staged": signed},
                    self.status | {"staged": signed | {"downloadOnly": False}},
                ],
            ):
                backend.stage_official(self.status, reference)
            upgrade.assert_called_once_with("--from-downloaded")
            repair.assert_called_once_with(unsigned, reference)
            arm.assert_called_once()

    def test_sealed_activation_guard_blocks_changed_download(self):
        downloaded = copy.deepcopy(DEPLOYMENT)
        downloaded["image"]["imageDigest"] = "sha256:" + "b" * 64
        downloaded["downloadOnly"] = True
        reference = backend.official_reference(DEPLOYMENT)
        guard = self.root / "trial"
        for changed in (True, False):
            candidate = copy.deepcopy(downloaded)
            candidate["downloadOnly"] = False
            if changed:
                candidate["image"]["imageDigest"] = "sha256:" + "c" * 64
            with (
                self.subTest(changed=changed),
                mock.patch.object(backend, "TRIAL_GUARD", guard),
                mock.patch.object(backend, "sealed_boot", return_value=True),
                mock.patch.object(backend, "remember_release"),
                mock.patch.object(backend, "bootc_upgrade"),
                mock.patch.object(
                    backend,
                    "bootc_status",
                    side_effect=[
                        self.status | {"staged": downloaded},
                        self.status | {"staged": candidate},
                    ],
                ),
                mock.patch("mertensia.boot_health.sealed.arm_trial") as arm,
            ):
                if changed:
                    with self.assertRaisesRegex(backend.UpdateError, "differs"):
                        backend.stage_official(self.status, reference)
                    self.assertTrue(guard.exists())
                    arm.assert_not_called()
                else:
                    backend.stage_official(self.status, reference)
                    arm.assert_called_once()
                    self.assertFalse(guard.exists())

    def test_pinned_local_incompatible_and_staged_deployments_are_preserved(self):
        cases = []
        for reference, transport in (
            ("ghcr.io/mertensiaos/mertensiaos@" + DIGEST, "registry"),
            ("localhost/mertensiaos:base", "containers-storage"),
        ):
            status = copy.deepcopy(self.status)
            status["booted"]["image"]["image"].update(
                image=reference, transport=transport
            )
            cases.append(status)
        cases += [
            self.status | {"staged": DEPLOYMENT},
            self.status | {"rollbackQueued": True},
            self.status | {"booted": self.status["booted"] | {"incompatible": True}},
        ]
        for signature in (None, "insecure", {"ostreeRemote": "other"}):
            status = copy.deepcopy(self.status)
            status["booted"]["image"]["image"]["signature"] = signature
            cases.append(status)
        for status in cases:
            with (
                self.subTest(status=status),
                mock.patch.object(backend, "bootc_status", return_value=status),
                mock.patch.object(backend.subprocess, "run") as run,
            ):
                self.assertTrue(backend.stage()["reason"])
                run.assert_not_called()

    def test_unhealthy_boot_or_network_defers_without_running_upgrade(self):
        for healthy, network in ((False, True), (True, False)):
            with (
                self.subTest(healthy=healthy, network=network),
                mock.patch.object(backend, "bootc_status", return_value=self.status),
                mock.patch.object(backend, "healthy_boot", return_value=healthy),
                mock.patch.object(backend, "unmetered_network", return_value=network),
                mock.patch.object(backend.subprocess, "run") as run,
            ):
                self.assertTrue(backend.stage()["reason"])
                run.assert_not_called()

    def test_health_requires_both_successful_active_units_started_this_boot(self):
        good = (
            "ActiveState=active\nResult=success\nExecMainStartTimestampMonotonic=123\n"
        )
        for bad in (
            "ActiveState=inactive\nResult=success\n",
            "ActiveState=failed\n",
            good.replace("123", "0"),
        ):
            with mock.patch.object(backend, "command", side_effect=[good, bad]):
                self.assertFalse(backend.healthy_boot())
        with mock.patch.object(backend, "command", return_value=good) as command:
            self.assertTrue(backend.healthy_boot())
        self.assertEqual(
            [call.args[0][2] for call in command.call_args_list],
            ["greenboot-healthcheck.service", "mertensia-boot-health-status.service"],
        )

    def test_network_accepts_only_global_unmetered_connections(self):
        for network_state in ("u 20", "u 50", "u 60", "u 70"):
            for metered in ("u 0", "u 1", "u 2", "u 3", "u 4", "garbage"):
                with (
                    self.subTest(state=network_state, metered=metered),
                    mock.patch.object(
                        backend, "command", side_effect=[network_state, metered]
                    ),
                ):
                    self.assertEqual(
                        backend.unmetered_network(),
                        network_state == "u 70" and metered in {"u 2", "u 4"},
                    )

    def test_failed_signature_disk_full_or_download_failure_never_claims_success(self):
        for code in (1, 28):
            with (
                self.subTest(code=code),
                mock.patch.object(backend, "bootc_status", return_value=self.status),
                mock.patch.object(backend, "skip_reason", return_value=None),
                mock.patch.object(backend, "release_order", return_value=(14, 1)),
                mock.patch.object(
                    backend.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], code),
                ),
            ):
                with self.assertRaises(backend.UpdateError):
                    backend.stage()
            public = json.loads(backend.STATUS.read_text())
            self.assertIsNone(public["staged_digest"])
            self.assertIn("failed", public["reason"])

    def test_interrupted_download_refreshes_actual_staged_state(self):
        with (
            mock.patch.object(backend, "bootc_status", return_value=self.status),
            mock.patch.object(backend, "skip_reason", return_value=None),
            mock.patch.object(backend, "release_order", return_value=(14, 1)),
            mock.patch.object(
                backend.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("bootc", 3600),
            ),
        ):
            with self.assertRaises(backend.UpdateError):
                backend.stage()
        self.assertIsNone(json.loads(backend.STATUS.read_text())["staged_digest"])

    def test_recovery_pauses_until_root_acknowledges_and_new_event_pauses_again(self):
        health.atomic_json(backend.EVENT, self.recovery)
        with (
            mock.patch.object(backend, "bootc_status", return_value=self.status),
            mock.patch.object(backend.subprocess, "run") as run,
        ):
            self.assertEqual(backend.stage()["recovery_pending"], "rollback-boot-a")
            run.assert_not_called()
        with (
            mock.patch.object(backend, "healthy_boot", return_value=True),
            mock.patch.object(backend, "bootc_status", return_value=self.status),
        ):
            self.assertIsNone(backend.resume()["recovery_pending"])
        self.assertEqual(backend.ACKNOWLEDGEMENT.stat().st_mode & 0o777, 0o600)
        health.atomic_json(
            backend.EVENT, self.recovery | {"event_id": "rollback-boot-b"}
        )
        self.assertEqual(backend.recovery_pending(), "rollback-boot-b")

    def test_resume_requires_healthy_boot_and_does_not_upgrade(self):
        with (
            mock.patch.object(backend, "healthy_boot", return_value=False),
            mock.patch.object(backend.subprocess, "run") as run,
        ):
            with self.assertRaises(backend.UpdateError):
                backend.resume()
            run.assert_not_called()

    def test_corrupt_recovery_and_acknowledgement_fail_closed(self):
        for value in ({}, [], {"version": 1, "event_id": 7}, {"event_id": "invalid"}):
            health.atomic_json(backend.EVENT, value)
            with self.subTest(value=value), self.assertRaises(backend.UpdateError):
                backend.recovery_pending()
        health.atomic_json(backend.EVENT, self.recovery)
        health.atomic_json(backend.ACKNOWLEDGEMENT, [])
        with self.assertRaises(backend.UpdateError):
            backend.recovery_pending()

    def test_cli_enforces_privilege_and_never_runs_on_live_or_container_systems(self):
        with (
            mock.patch.object(backend.os, "geteuid", return_value=1000),
            mock.patch.object(backend, "stage") as stage,
            mock.patch.object(backend, "resume") as resume,
        ):
            self.assertEqual(backend.main(["stage"]), 1)
            self.assertEqual(backend.main(["resume"]), 1)
            self.assertEqual(backend.main(["status"]), 0)
            stage.assert_not_called()
            resume.assert_not_called()
        with (
            mock.patch.object(backend.os, "geteuid", return_value=0),
            mock.patch.object(backend, "installed_system", return_value=False),
            mock.patch.object(backend, "stage") as stage,
        ):
            self.assertEqual(backend.main(["stage"]), 0)
            stage.assert_not_called()

    def test_commands_bound_runtime_and_hide_private_output(self):
        with mock.patch.object(
            backend.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 1, "secret", "secret"),
        ):
            with self.assertRaisesRegex(
                backend.UpdateError, "bootc exited with status 1"
            ):
                backend.command(["bootc", "status"])

    def test_status_keeps_attempt_history_and_publishes_only_selected_image_metadata(
        self,
    ):
        status = copy.deepcopy(self.status)
        status["booted"]["image"].update(
            version="45.20261105.1", private="registry token"
        )
        backend.record_attempt("downloading")
        attempt = json.loads((backend.STATE / "attempt.json").read_text())
        self.assertTrue(attempt["last_attempt"])
        self.assertIsNone(attempt["last_successful_check"])
        backend.record_attempt("idle", successful=True)
        record = backend.publish(status)
        self.assertEqual(
            record["booted"], {"digest": DIGEST, "version": "45.20261105.1"}
        )
        self.assertTrue(record["last_successful_check"])
        self.assertNotIn("registry token", json.dumps(record))
        self.assertEqual(
            backend.publish(status)["last_successful_check"],
            record["last_successful_check"],
        )
        backend.BOOT_ID.write_text("boot-b")
        after_boot = backend.publish(status)
        self.assertIsNone(after_boot["activity"])
        self.assertEqual(
            after_boot["last_successful_check"], record["last_successful_check"]
        )

    def test_deferred_staging_does_not_record_a_successful_remote_check(self):
        with (
            mock.patch.object(backend, "bootc_status", return_value=self.status),
            mock.patch.object(
                backend, "skip_reason", return_value="Waiting for unmetered internet"
            ),
        ):
            record = backend.stage()
        self.assertIsNone(record["last_successful_check"])
        self.assertEqual(record["activity"], "deferred")

    def test_busy_lock_fails_without_waiting_for_an_active_download(self):
        with backend.locked():
            with (
                self.assertRaisesRegex(backend.UpdateError, "already running"),
                backend.locked(blocking=False),
            ):
                self.fail("Acquired an update lock twice")

    def test_notifications_are_once_per_user_and_clear_after_boot(self):
        status = backend.publish(self.status | {"staged": DEPLOYMENT})
        seen = self.root / "user-a/seen.json"
        send = mock.Mock()
        self.assertTrue(notifier.deliver_update(backend.STATUS, seen, send, "boot-a"))
        self.assertFalse(notifier.deliver_update(backend.STATUS, seen, send, "boot-a"))
        self.assertFalse(notifier.deliver_update(backend.STATUS, seen, send, "boot-b"))
        self.assertTrue(
            notifier.deliver_update(
                backend.STATUS, self.root / "user-b/seen.json", send, "boot-a"
            )
        )
        self.assertEqual(send.call_count, 2)
        self.assertEqual(seen.stat().st_mode & 0o777, 0o600)
        health.atomic_json(backend.STATUS, status | {"staged_digest": None})
        self.assertFalse(notifier.deliver_update(backend.STATUS, seen, send, "boot-a"))
        self.assertEqual(json.loads(seen.read_text()), {})

    def test_status_operation_refreshes_manual_staging_and_removal_for_notifications(
        self,
    ):
        seen = self.root / "seen.json"
        send = mock.Mock()
        with (
            mock.patch.object(backend.os, "geteuid", return_value=0),
            mock.patch.object(backend, "installed_system", return_value=True),
            mock.patch.object(
                backend,
                "bootc_status",
                side_effect=[
                    self.status | {"staged": copy.deepcopy(DEPLOYMENT)},
                    self.status,
                ],
            ),
            mock.patch.object(backend, "stage") as stage,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(backend.main(["status"]), 0)
            self.assertEqual(
                json.loads(backend.STATUS.read_text())["staged_digest"], DIGEST
            )
            self.assertTrue(
                notifier.deliver_update(backend.STATUS, seen, send, "boot-a")
            )
            self.assertEqual(backend.main(["status"]), 0)
            self.assertIsNone(json.loads(backend.STATUS.read_text())["staged_digest"])
            self.assertFalse(
                notifier.deliver_update(backend.STATUS, seen, send, "boot-a")
            )
            stage.assert_not_called()
        send.assert_called_once()
        self.assertEqual(json.loads(seen.read_text()), {})

    def test_notification_failure_is_retried_and_pause_suppresses_restart(self):
        status = backend.publish(self.status | {"staged": DEPLOYMENT})
        seen = self.root / "seen.json"
        with self.assertRaises(OSError):
            notifier.deliver_update(
                backend.STATUS, seen, mock.Mock(side_effect=OSError("no bus")), "boot-a"
            )
        self.assertFalse(seen.exists())
        health.atomic_json(
            backend.STATUS, status | {"recovery_pending": "rollback-boot-a"}
        )
        send = mock.Mock()
        self.assertFalse(notifier.deliver_update(backend.STATUS, seen, send, "boot-a"))
        send.assert_not_called()

    def test_recovery_notification_explains_update_pause(self):
        health.atomic_json(backend.EVENT, self.recovery)
        backend.publish(self.status)
        send = mock.Mock()
        self.assertTrue(
            notifier.deliver(
                backend.EVENT, self.root / "seen.json", send, backend.STATUS
            )
        )
        self.assertIn("OS Updates in Mertensia System", send.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
