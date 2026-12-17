import importlib.util
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def script(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = script("release-sources")
assemble = script("assemble-sources")


def image(rows):
    return {
        "packages": [
            {"rpm": row, "vendor": "Fedora Project", "license": "fixture"}
            for row in rows
        ]
    }


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.inputs = release.BUILD["read_lock"]()["inputs"]

    def test_real_lock_both_editions_and_shared_installer_dependencies(self):
        for desktop, key in (
            ("gnome", "payload_inventory"),
            ("plasma", "plasma_inventory"),
        ):
            rows = self.inputs[key]
            delta = self.inputs["transactions"]["installer"]
            live = (set(rows) - set(delta["removed"])) | set(delta["added"])
            records = release.sources(
                self.inputs, desktop, {"payload": image(rows), "installer": image(live)}
            )
            self.assertEqual(
                set(records), {row.split("\t")[-1] for row in live.union(rows)}
            )
            self.assertTrue(any(s.startswith("kernel-") for s in records))
            self.assertEqual(
                sum(r["kind"] == "local" for r in records.values()),
                int(desktop == "plasma"),
            )
            self.assertEqual(
                sum(r["kind"] == "vendor-review" for r in records.values()), 2
            )
            for name in release.REBUILDS:
                (record,) = [
                    r
                    for r in records.values()
                    if r["kind"] == "rebuild" and r["file"].startswith(name + "-")
                ]
                (item,) = self.inputs["transactions"][name + "-source"]["packages"]
                self.assertEqual(record["sha256"], item["sha256"])
                self.assertTrue(all((ROOT / f).is_file() for f in record["project"]))
            release.bundle_sources(self.inputs, records)
            for transaction in self.inputs["transactions"].values():
                for item in transaction["packages"]:
                    if not item["file"].endswith(".src.rpm"):
                        self.assertIn(item["rpm"].split("\t")[-1], records)

    def test_fail_closed_on_drift_and_unknown_provenance(self):
        rows = self.inputs["payload_inventory"]
        with self.assertRaisesRegex(ValueError, "installer inventory"):
            release.sources(
                self.inputs, "gnome", {"payload": image(rows), "installer": image(rows)}
            )
        with self.assertRaisesRegex(ValueError, "payload inventory"):
            release.sources(self.inputs, "gnome", {"payload": image(rows + rows[:1])})
        bad = image(rows)
        bad["packages"][0]["vendor"] = "Unknown"
        with self.assertRaisesRegex(ValueError, "vendor"):
            release.sources(self.inputs, "gnome", {"payload": bad})
        for source in (
            "(none)",
            "../bogus-1-1.src.rpm",
            "skopeo-1-2.mertensia9.src.rpm",
        ):
            changed = rows + ["extra\t0\t1\t2\tx86_64\t" + source]
            with self.assertRaises(ValueError):
                release.sources(
                    self.inputs | {"payload_inventory": changed},
                    "gnome",
                    {"payload": image(changed)},
                )

    def test_brave_upgrade_uses_new_transaction_hash_for_both_editions(self):
        packages = self.inputs["transactions"]["brave"]["packages"]
        (origin,) = [
            item for item in packages if item["rpm"].startswith("brave-origin\t")
        ]
        previous = origin["rpm"]
        updated = "brave-origin\t0\t999.0\t1\tx86_64\tbrave-origin-999.0-1.src.rpm"
        origin.update(
            rpm=updated, file="brave-origin-999.0-1.x86_64.rpm", sha256="a" * 64
        )
        for desktop, key in (
            ("gnome", "payload_inventory"),
            ("plasma", "plasma_inventory"),
        ):
            rows = self.inputs[key]
            rows[rows.index(previous)] = updated
            records = release.sources(self.inputs, desktop, {"payload": image(rows)})
            self.assertEqual(
                records["brave-origin-999.0-1.src.rpm"]["binary_sha256"],
                origin["sha256"],
            )
            with (
                patch.dict(origin, rpm=previous),
                self.assertRaisesRegex(ValueError, "locked Brave"),
            ):
                release.sources(self.inputs, desktop, {"payload": image(rows)})

    def test_rebuild_and_plasma_defaults_must_match_exact_input(self):
        rows = self.inputs["plasma_inventory"]
        for name in ("mertensia-plasma", "accountsservice"):
            changed = [
                row.replace(".mertensia", ".mertensia9")
                if row.startswith(name + "\t")
                else row
                for row in rows
            ]
            with self.assertRaises(ValueError):
                release.sources(
                    self.inputs | {"plasma_inventory": changed},
                    "plasma",
                    {"payload": image(changed)},
                )

    def test_every_patched_file_receives_a_dated_notice(self):
        for _, filename in release.REBUILDS.values():
            patch_text = (ROOT / "system/patches" / filename).read_text()
            files = patch_text.split("+++ b/")[1:]
            self.assertTrue(files)
            for section in files:
                self.assertRegex(
                    section, r"\n\+.*Modified by MertensiaOS on \d{4}-\d\d-\d\d"
                )

    def test_query_uses_resolved_image_and_checks_revision(self):
        labels = {
            "io.github.mertensiaos.desktop": "gnome",
            "io.github.mertensiaos.input-lock": "lock",
            "org.opencontainers.image.revision": "revision",
        }
        info = json.dumps(
            [{"Config": {"Labels": labels}, "Id": "id", "Digest": "digest"}]
        )
        row = self.inputs["payload_inventory"][0]
        with patch.dict(release.BUILD, output=lambda *args: info):
            with self.assertRaisesRegex(ValueError, "revision"):
                release.inspect_image("tag", "gnome", "lock", "other")
        with patch(
            "subprocess.check_output", side_effect=[info, row + "\tMIT\tFedora Project"]
        ) as query:
            result = release.inspect_image("tag", "gnome", "lock", "revision")
            self.assertEqual(result["packages"][0]["rpm"], row)
            command = query.call_args.args[0]
            self.assertIn("--pull=never", command)
            self.assertIn("id", command)
            self.assertNotIn("tag", command)

    def test_staged_refresh_binds_actual_lock_and_project_archive(self):
        lock = {"inputs": self.inputs, "schema": 1, "bundle": "local"}
        version = "lock-" + release.BUILD["input_id"](lock)
        files = (
            "Containerfile.installer",
            "scripts/build-skopeo.sh",
            "scripts/iso-image.sh",
            "system/gnome/cc-mertensia-accounts.c",
            "LICENSES/GPL-3.0-or-later.txt",
        )
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work) / "repo"
            out = Path(work) / "evidence"
            repo.mkdir()

            def command(*args):
                return subprocess.check_output(args, cwd=repo, text=True).strip()

            command("git", "init", "-q")
            for name in files:
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_bytes((ROOT / name).read_bytes())
            command("git", "add", ".")
            command(
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "commit",
                "--no-gpg-sign",
                "-qm",
                "test: create source fixture",
            )
            head = command("git", "rev-parse", "HEAD")
            (repo / "build-inputs").mkdir()
            (repo / "build-inputs/lock.json").write_text(json.dumps(lock))
            args = SimpleNamespace(
                output=out,
                desktop="gnome",
                image="payload",
                installer_image=None,
                check_only=False,
                version=version,
            )
            with (
                patch.dict(
                    release.BUILD,
                    read_lock=lambda: lock,
                    recipe=lambda: self.inputs["recipe"],
                    output=command,
                    run=command,
                ),
                patch.object(
                    release,
                    "inspect_image",
                    return_value=image(self.inputs["payload_inventory"]),
                ) as query,
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
            ):
                release.capture(args)
            query.assert_called_once_with("payload", "gnome", "refresh", None)
            data = json.loads((out / "sources.json").read_bytes())
            self.assertEqual(data["commit"], head)
            self.assertEqual(data["scope"], "rpm-bundle")
            inventory = json.loads((out / "retained-rpms.cdx.json").read_bytes())
            self.assertEqual(inventory["metadata"]["component"]["version"], version)
            self.assertEqual(
                len(inventory["components"]),
                sum(
                    len(plan["packages"])
                    for plan in self.inputs["transactions"].values()
                ),
            )
            self.assertEqual(json.loads((out / "lock.json").read_bytes()), lock)
            assemble.verify(out / "lock.json", data["lock_sha256"])
            assemble.verify(out / "project.tar.gz", data["project_sha256"])
            with tarfile.open(out / "project.tar.gz") as project:
                self.assertNotIn(
                    "MertensiaOS/build-inputs/lock.json", project.getnames()
                )
                for name in files:
                    self.assertIn("MertensiaOS/" + name, project.getnames())


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_missing_sources_reported_together_without_network(self):
        names = ["kernel-1-2.src.rpm", "bash-3-4.src.rpm"]
        records = {name: {"kind": "fedora", "file": name} for name in names}
        with (
            patch.object(assemble, "urlopen") as download,
            self.assertRaises(ValueError) as caught,
        ):
            assemble.collect(records, self.root, [], "db")
        download.assert_not_called()
        for name in names:
            self.assertIn(name, str(caught.exception))

    def test_download_fallback_caches_only_verified_content(self):
        name = "Example-lib-1.2-3.fc45.src.rpm"
        mirrors = [
            "https://first/{initial}/{file}",
            "https://second/{name}/{version}/{release}/{file}",
        ]
        first, second = BytesIO(b"bad"), BytesIO(b"good")
        first.url, second.url = mirrors
        with (
            patch.object(assemble, "urlopen", side_effect=[first, second]) as fetch,
            patch.object(
                assemble,
                "verify_rpm",
                side_effect=[ValueError("signature"), None, None],
            ),
        ):
            path = assemble.acquire(self.root, name, mirrors, "db", None)
            self.assertEqual(path.read_bytes(), b"good")
            self.assertEqual(
                fetch.call_args.args[0], "https://second/Example-lib/1.2/3.fc45/" + name
            )
            assemble.acquire(self.root, name, mirrors, "db", None)
            self.assertEqual(fetch.call_count, 2)

    def test_signature_header_and_locked_digest_are_all_required(self):
        path = self.root / "sample-1-2.src.rpm"
        path.write_bytes(b"test")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            assemble.verify_rpm(path, "db", "0" * 64)
        with patch.object(
            subprocess, "run", side_effect=subprocess.CalledProcessError(1, "rpmkeys")
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                assemble.verify_rpm(path, "db", None)
        with (
            patch.object(subprocess, "run") as check,
            patch.object(subprocess, "check_output", return_value="wrong"),
        ):
            with self.assertRaisesRegex(ValueError, "header"):
                assemble.verify_rpm(path, "db", assemble.checksum(path))
            self.assertIn("_pkgverify_level signature", check.call_args.args[0])

    def test_vendor_review_binds_both_archives_and_binary(self):
        source = "brave-origin-1-1.src.rpm"
        record = {"binary_sha256": "a" * 64}
        with self.assertRaisesRegex(ValueError, "review required"):
            assemble.vendor_files(self.root, source, record)
        archive = self.root / (source + ".tar.gz")
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(__file__, arcname="fixture.py")
        review = self.root / (source + ".json")
        review.write_text(
            json.dumps(
                record
                | {
                    "source_rpm": source,
                    "archive_sha256": assemble.checksum(archive),
                    "approved": True,
                    "public_notice": "Test only",
                }
            )
        )
        self.assertEqual(
            assemble.vendor_files(self.root, source, record), [review, archive]
        )
        with self.assertRaisesRegex(ValueError, "binary"):
            assemble.vendor_files(self.root, source, {"binary_sha256": "b" * 64})
        archive.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            assemble.vendor_files(self.root, source, record)
