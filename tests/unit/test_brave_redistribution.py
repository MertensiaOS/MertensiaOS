"""Offline regression checks for Brave's standalone package audit."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


audit = script("check-brave")
sources = script("check-brave-sources")


class BraveRedistributionTests(unittest.TestCase):
    def test_source_sheet_tracks_reviewed_revisions(self):
        sheet = (ROOT / "docs/brave-sources.md").read_text()
        for revision in (sources.TAG, sources.BROWSER, audit.CORE, audit.CHROMIUM, sources.KEYRING, sources.RUST):
            self.assertIn(revision, sheet)

    def test_inventory_and_package_changes_require_review(self):
        inputs = json.loads((ROOT / "build-inputs/lock.json").read_bytes())["inputs"]
        for name in ("common_inventory", "payload_inventory", "plasma_inventory"):
            with self.subTest(name=name), patch.dict(inputs, {name: []}):
                with self.assertRaisesRegex(ValueError, name):
                    audit.packages(inputs, ROOT)
        items = inputs["transactions"]["brave"]["packages"]
        for item in items:
            if item["file"] in audit.PACKAGES:
                with self.subTest(name=item["file"]), patch.dict(item, sha256="0" * 64):
                    with self.assertRaisesRegex(ValueError, "review sources"):
                        audit.packages(inputs, ROOT)

    def test_bad_bytes_rejected_before_unpacking(self):
        inputs = json.loads((ROOT / "build-inputs/lock.json").read_bytes())["inputs"]
        with tempfile.TemporaryDirectory() as tmp:
            for name in audit.PACKAGES:
                (Path(tmp) / name).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "Wrong digest"):
                audit.packages(inputs, Path(tmp))

    def test_launcher_keeps_metadata_and_arguments(self):
        prefix = b"Exec=/usr/bin/brave-origin-stable"
        original = b"Name=Brave Origin\nIcon=brave-origin\n" + b"".join(
            prefix + arg + b"\n" for arg in (b" %U", b"", b" --incognito"))
        expected = original.replace(prefix, prefix + b" --skip-origin-startup-dialog")
        self.assertEqual(audit.launcher(original), expected)
        for invalid in (expected, original.replace(b" %U", b""), original + b"Exec=other\n"):
            with self.assertRaisesRegex(ValueError, "actions"):
                audit.launcher(invalid)

    def test_credits_require_reviewed_content(self):
        html = b"notices"
        header = struct.pack("<IB3xHHHIHI", 5, 1, 1, 0, 42, 24, 0, 24 + len(html))
        with patch.dict(sys.modules, brotli=Mock()), patch.object(audit, "CREDITS", hashlib.sha256(html).hexdigest()):
            self.assertEqual(audit.credits(header + html), html)
            with self.assertRaisesRegex(ValueError, "credits"):
                audit.credits(header + html[:-1])

    def test_moved_or_unverified_source_tag(self):
        ref = {"object": {"type": "tag", "sha": "abc"}}
        tag = {"tag": sources.TAG, "object": {"sha": audit.CORE}, "verification": {"verified": True}}
        for field, value in (("verification", {"verified": False}), ("object", {"sha": "other"})):
            with self.subTest(field=field), patch.dict(tag, {field: value}):
                with patch.object(sources, "fetch", side_effect=[json.dumps(ref), json.dumps(tag)]):
                    with self.assertRaisesRegex(ValueError, "brave-core"):
                        sources.project("brave-core", audit.CORE)

    def test_wrong_upstream_rpm(self):
        release = {"tag_name": sources.TAG, "assets": [{"name": next(iter(audit.PACKAGES)), "digest": "wrong"}]}
        with patch.object(sources, "fetch", return_value=json.dumps(release)):
            with self.assertRaisesRegex(ValueError, "brave-origin"):
                sources.verify(audit.CORE, audit.CHROMIUM, audit.PACKAGES, ROOT, {})
