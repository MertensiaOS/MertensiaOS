"""Exercise the same file allowlist in CI and immediately before auto-merge."""

from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/check-refresh-paths.sh"


class RefreshPathsTests(unittest.TestCase):
    def test_only_regular_input_modifications(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "user.name=test",
                        "-c",
                        "user.email=test@example.org",
                        *args,
                    ],
                    cwd=root,
                    text=True,
                ).strip()

            def check(expected):
                git("add", ".")
                git("commit", "--no-gpg-sign", "-qm", "test")
                result = subprocess.run(
                    ["bash", SCRIPT, base, "HEAD"], cwd=root, capture_output=True
                )
                self.assertEqual(result.returncode == 0, expected, result.stderr)

            git("init", "-q")
            (root / "build-inputs").mkdir()
            lock = root / "build-inputs/lock.json"
            config = root / "build-inputs/config.json"
            for item in (lock, config):
                item.write_text("original")
            git("add", ".")
            git("commit", "--no-gpg-sign", "-qm", "base")
            base = git("rev-parse", "HEAD")
            lock.write_text("refresh")
            check(True)
            config.write_text("refresh")
            check(True)
            config.unlink()
            config.symlink_to(lock)
            check(False)
            config.unlink()
            config.write_text("refresh")
            (root / "sign.sh").write_text("untrusted")
            check(False)
