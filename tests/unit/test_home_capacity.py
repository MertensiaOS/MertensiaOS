"""Storage accounting and safe growth of concurrent encrypted homes."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from mertensia.accounts import capacity, client, operations, state
from mertensia.accounts.capacity import GIB, STEP
from mertensia.accounts.validation import RequestError


def volume(total, free):
    return SimpleNamespace(f_blocks=total // 4096, f_bavail=free // 4096, f_frsize=4096)


class CapacityTests(unittest.TestCase):
    def test_reserve_and_initial_sizes(self):
        for total, protected in ((24, 4), (48, 6), (512, 32)):
            self.assertEqual(capacity.reserve(total * GIB), protected * GIB)
        with self.assertRaisesRegex(RequestError, "Not enough space"):
            capacity.initial_size(2 * GIB - 1)
        self.assertEqual(capacity.initial_size(2 * GIB), 2 * GIB)
        self.assertEqual(capacity.initial_size(32 * GIB + 3 * STEP), 8 * GIB)
        self.assertEqual(capacity.initial_size(512 * GIB), 16 * GIB)

    def test_capacity_denial_never_starts_creation(self):
        ops = operations.SystemOperations()
        ops._manager = mock.Mock()
        with (
            mock.patch.object(
                capacity, "available", return_value=capacity.MIN_HOME - 1
            ),
            self.assertRaisesRegex(RequestError, "Not enough space"),
        ):
            ops.create_home(
                {
                    "username": "alice",
                    "real_name": "Alice",
                    "admin": True,
                    "password": "disposable",
                }
            )
        ops.manager.CreateHome.assert_not_called()

    def test_sparse_legacy_reservations_and_rounding(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            mock.patch.object(
                capacity.os,
                "statvfs",
                return_value=volume(48 * GIB, 16 * GIB + STEP // 2),
            ),
        ):
            directory = Path(temp)
            (directory / "alice").mkdir()
            self.assertEqual(capacity.available(directory), 10 * GIB - STEP)
            with (directory / "alice.home").open("wb") as image:
                image.truncate(6 * GIB)
            self.assertEqual(capacity.available(directory), 4 * GIB - STEP)
            with (directory / "bob.home").open("wb") as image:
                image.truncate(6 * GIB)
            self.assertEqual(capacity.available(directory), 0)
            (directory / "untrusted.home").symlink_to("alice.home")
            with self.assertRaises(RequestError):
                capacity.available(directory)

    def test_no_double_charge_for_preallocated_images(self):
        directory = mock.Mock()
        image = mock.Mock()
        image.name = "alice.home"
        image.lstat.return_value = SimpleNamespace(
            st_mode=0o100600, st_size=8 * GIB, st_blocks=(8 * GIB + 4096) // 512
        )
        directory.iterdir.return_value = [image]
        with mock.patch.object(
            capacity.os, "statvfs", return_value=volume(48 * GIB, 16 * GIB)
        ):
            self.assertEqual(capacity.available(directory), 10 * GIB - STEP)


class GrowthTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.image = self.root / "alice.home"
        self.image.touch()
        self.resize("alice", 8 * GIB, "{}", 120)
        self.enterContext(mock.patch.object(capacity, "HOME_ROOT", self.root))
        self.mount = self.enterContext(
            mock.patch.object(Path, "is_mount", return_value=True)
        )
        self.fs = self.enterContext(
            mock.patch.object(capacity.os, "statvfs", return_value=volume(8 * GIB, GIB))
        )
        self.space = self.enterContext(
            mock.patch.object(capacity, "available", return_value=16 * GIB)
        )
        self.record = dict(
            storage="luks", fileSystemType="ext4", diskSize=2 * GIB, **capacity.POLICY
        )
        self.operations = mock.Mock()
        self.operations.manager.GetHomeByName.return_value = (1000, "active")
        self.operations.manager.ResizeHome.side_effect = self.resize

    def resize(self, name, target, secret, timeout):
        with self.image.open("r+b") as image:
            image.truncate(target)

    def grow(self, automatic=True):
        capacity.grow(self.operations, "alice", self.record, automatic=automatic)

    def test_grows_from_actual_size_and_caps_at_remaining_budget(self):
        self.grow()
        self.operations.manager.ResizeHome.assert_called_once_with(
            "alice", 10 * GIB, "{}", timeout=120
        )
        self.record["perMachine"] = [{"diskSize": 10 * GIB, "rebalanceWeight": 0}]
        self.space.return_value = STEP
        self.grow()
        self.assertEqual(self.image.stat().st_size, 10 * GIB + STEP)

    def test_unmanaged_and_overridden_homes_are_untouched(self):
        for change in [
            dict(storage="directory"),
            dict(fileSystemType="btrfs"),
            dict(autoResizeMode="grow"),
            dict(rebalanceWeight=10),
            dict(luksOfflineDiscard=True),
            dict(luksDiscard=True),
            dict(imagePath="/other/path"),
            dict(perMachine=[{"rebalanceWeight": 1}]),
        ]:
            with self.subTest(change=change), mock.patch.dict(self.record, change):
                self.grow()
                with self.assertRaisesRegex(RequestError, "managed storage"):
                    self.grow(False)
        self.operations.manager.ResizeHome.assert_not_called()

    def test_inactive_and_unmounted_homes_are_skipped(self):
        for state, mounted in [
            ("active", False),
            ("inactive", True),
            ("resizing", True),
        ]:
            self.operations.manager.GetHomeByName.return_value = (1000, state)
            self.mount.return_value = mounted
            self.grow()
            with self.assertRaisesRegex(RequestError, "Sign in"):
                self.grow(False)
        self.operations.manager.ResizeHome.assert_not_called()

    def test_low_system_space_blocks_both_paths(self):
        self.space.return_value = 0
        self.grow()
        with self.assertRaisesRegex(RequestError, "Not enough space"):
            self.grow(False)
        self.operations.manager.ResizeHome.assert_not_called()

    def test_only_manual_expansion_with_ample_home_space(self):
        self.fs.return_value = volume(8 * GIB, 2 * GIB)
        self.grow()
        self.operations.manager.ResizeHome.assert_not_called()
        self.grow(False)
        self.assertEqual(self.image.stat().st_size, 10 * GIB)

    def test_unconfirmed_resize_is_not_retried(self):
        resize = self.operations.manager.ResizeHome
        resize.side_effect = None
        with self.assertRaisesRegex(RequestError, "confirm"):
            self.grow()
        resize.assert_called_once()
        resize.reset_mock()
        resize.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.grow()
        resize.assert_called_once()

    def test_timer_rechecks_active_homes_inside_the_lifecycle_lock(self):
        self.operations.manager.ListHomes.return_value = [
            ("bob", 1000, "inactive"),
            ("alice", 1001, "active"),
        ]
        with (
            mock.patch.object(
                operations, "SystemOperations", return_value=self.operations
            ),
            mock.patch.object(state, "lifecycle_lock") as lock,
        ):

            def check_lock(name):
                lock.return_value.__enter__.assert_called_once()
                lock.return_value.__exit__.assert_not_called()
                self.assertEqual(name, "alice")
                return self.record

            self.operations.home_record.side_effect = check_lock
            self.assertEqual(capacity.main(), 0)
            lock.assert_called_once_with(state.DEFAULT_PATHS.lock)
            lock.return_value.__exit__.assert_called_once()
            self.assertEqual(self.image.stat().st_size, 10 * GIB)

    def test_large_homes_use_capped_threshold_and_growth_step(self):
        self.resize("alice", 100 * GIB, "{}", 120)
        self.fs.return_value = volume(100 * GIB, 4 * GIB)
        self.grow()
        self.operations.manager.ResizeHome.assert_not_called()
        self.fs.return_value = volume(100 * GIB, 4 * GIB - 4096)
        self.grow()
        self.assertEqual(self.image.stat().st_size, 108 * GIB)

    def test_profile_reports_current_capacity_and_legacy_warning(self):
        text, expandable = client.storage_status("alice", self.record, True)
        self.assertIn("8 GiB reserved", text)
        self.assertIn("1.0 GiB available", text)
        self.assertTrue(expandable)
        self.assertFalse(client.storage_status("alice", self.record, False)[1])
        text, expandable = client.storage_status("alice", {"storage": "luks"}, True)
        self.assertIn("Unmanaged", text)
        self.assertFalse(expandable)
