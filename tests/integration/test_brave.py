"""Host-side failure cases for guest browser diagnostics."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from integration import brave_probe as probe, guest


class BraveProbeTests(unittest.TestCase):
    def policies(self):
        return {
            "chromePolicies": {
                name: {
                    "value": value,
                    "level": level,
                    "scope": "machine",
                    "source": "platform",
                }
                for level, policies in probe.POLICIES.items()
                for name, value in policies.items()
            }
        }

    def test_accepts_effective_machine_policies(self):
        self.assertEqual(len(probe.validate_policies(self.policies())), 6)

    def test_rejects_missing_policy_and_ambiguous_exports(self):
        export = self.policies()
        del export["chromePolicies"]["SitePerProcess"]
        for value in (export, [self.policies(), self.policies()]):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                probe.validate_policies(value)

    def test_rejects_wrong_types_values_levels_sources_and_scopes(self):
        for field, value in (
            ("value", 1),
            ("value", False),
            ("level", "recommended"),
            ("scope", "user"),
            ("source", "cloud"),
        ):
            export = self.policies()
            export["chromePolicies"]["SitePerProcess"][field] = value
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(RuntimeError),
            ):
                probe.validate_policies(export)

    def test_rejects_errors_ignored_and_unknown_policies(self):
        for field in (
            "error",
            "warning",
            "ignored",
            "unknown",
            "deprecated",
            "conflicts",
        ):
            export = self.policies()
            export["chromePolicies"]["SitePerProcess"][field] = True
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                probe.validate_policies(export)
        export = self.policies()
        export["chromePolicies"]["UnknownPolicy"] = {"error": "Unknown policy"}
        with self.assertRaises(RuntimeError):
            probe.validate_policies(export)

    def test_requires_every_native_sandbox_layer(self):
        status = dict.fromkeys(
            ("userNs", "pidNs", "netNs", "seccompBpf", "seccompTsync"), True
        )
        status["suid"] = False
        probe.validate_sandbox(status)
        for key in status:
            bad = copy.copy(status)
            bad[key] = not bad[key]
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                probe.validate_sandbox(bad)

    def test_refuses_root_browser(self):
        with (
            mock.patch.object(probe.os, "geteuid", return_value=0),
            self.assertRaisesRegex(RuntimeError, "unprivileged"),
        ):
            probe.probe()

    def test_restarts_with_independent_profiles_on_the_same_origin(self):
        original = Path("/profiles/original")
        url = "http://127.0.0.1:8123/"
        other, reopened = mock.Mock(), mock.Mock()
        other.evaluate.side_effect = [True, True]
        reopened.evaluate.return_value = True
        with mock.patch.object(
            probe, "Browser", side_effect=[other, reopened]
        ) as launch:
            probe.check_profile_storage(original, url)
        self.assertEqual(
            launch.call_args_list,
            [mock.call(Path("/profiles/other")), mock.call(original)],
        )
        for browser in (other, reopened):
            browser.page.assert_called_once_with(url)
            browser.quit.assert_called_once_with()
            browser.close.assert_called_once_with()

    def test_rejects_storage_leaks_failed_writes_and_lost_profiles(self):
        for reads, expected in (
            ([False], "inherited"),
            ([True, False], "could not write"),
            ([True, True, False], "after restart"),
        ):
            other, reopened = mock.Mock(), mock.Mock()
            other.evaluate.side_effect = reads[:2]
            reopened.evaluate.side_effect = reads[2:]
            with (
                self.subTest(expected=expected),
                mock.patch.object(probe, "Browser", side_effect=[other, reopened]),
                self.assertRaisesRegex(RuntimeError, expected),
            ):
                probe.check_profile_storage(
                    Path("/profiles/original"), "http://127.0.0.1/"
                )
            other.close.assert_called_once_with()
            if len(reads) == 3:
                reopened.close.assert_called_once_with()

    def test_guest_cleans_disposable_account_after_probe_failure(self):
        commands = []

        def run(argv, **kwargs):
            commands.append(argv)
            if argv[:2] == ["systemctl", "start"]:
                raise RuntimeError("browser failed")
            return ""

        with (
            mock.patch.object(guest, "role", return_value="payload"),
            mock.patch.object(guest, "TEST_STATE"),
            mock.patch.object(
                guest.subprocess, "run", return_value=mock.Mock(returncode=2)
            ),
            mock.patch.object(guest, "run", side_effect=run),
        ):
            with self.assertRaisesRegex(RuntimeError, "browser failed"):
                guest.brave_checks()
        unit = "mertensia-integration-brave.service"
        self.assertEqual(
            commands[1:],
            [
                ["systemctl", "start", unit],
                ["systemctl", "stop", unit],
                ["userdel", "--remove", "mertensia-browser-test"],
            ],
        )

    def test_guest_reads_fresh_probe_result_and_removes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            report = state / "brave-probe.json"
            report.write_text('{"stale": true}')

            def run(argv, **kwargs):
                if argv[:2] == ["systemctl", "start"]:
                    self.assertFalse(report.exists())
                    report.write_text('{"page_rendered": true}')
                return ""

            with (
                mock.patch.object(guest, "role", return_value="payload"),
                mock.patch.object(guest, "TEST_STATE", state),
                mock.patch.object(
                    guest.subprocess, "run", return_value=mock.Mock(returncode=2)
                ),
                mock.patch.object(guest, "run", side_effect=run),
            ):
                self.assertEqual(guest.brave_checks(), {"page_rendered": True})
            self.assertFalse(report.exists())

    def test_guest_refuses_live_image_and_existing_account(self):
        with (
            mock.patch.object(guest, "role", return_value="live"),
            mock.patch.object(guest, "run") as run,
        ):
            with self.assertRaisesRegex(RuntimeError, "installed system"):
                guest.brave_checks()
            run.assert_not_called()
        with (
            mock.patch.object(guest, "role", return_value="payload"),
            mock.patch.object(
                guest.subprocess, "run", return_value=mock.Mock(returncode=0)
            ),
            mock.patch.object(guest, "run") as run,
        ):
            with self.assertRaisesRegex(RuntimeError, "already exists"):
                guest.brave_checks()
            run.assert_not_called()
