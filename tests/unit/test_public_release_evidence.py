import hashlib
from io import BytesIO
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml


ROOT = Path(__file__).resolve().parents[2]
PUBLIC = runpy.run_path(str(ROOT / "scripts/audit-public.py"))
SOURCES = runpy.run_path(str(ROOT / "scripts/check-public-sources.py"))


def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / (name + ".yml")).read_text())["jobs"]


class PublicAuditTests(unittest.TestCase):
    def test_manifest_matches_only_exact_layer_and_preserves_digest_on_scan_error(self):
        layer = "sha256:" + "1" * 64
        body = json.dumps({"layers": [{"digest": layer}]}).encode()
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        response = Mock(content=body, headers={"Docker-Content-Digest": digest})
        response.json.return_value = json.loads(body)
        inspect = PUBLIC["inspect"]
        with patch.dict(inspect.__globals__, get=Mock(return_value=response), scan=Mock(side_effect=ValueError("bad"))):
            self.assertEqual(inspect("base", {}, "v", {"other": ["path"]}, [])["status"], "inconclusive")
            result = inspect("base", {}, "v", {layer: ["path"]}, ["v"])
            self.assertEqual(result, {"digest": digest, "observed_paths": {layer: ["path"]}, "error": "bad"})
            response.headers["Docker-Content-Digest"] = layer
            self.assertIn("mismatch", inspect("base", {}, "v", {}, [])["error"])

    def test_page_links_cannot_redirect_pull_tokens(self):
        pages = PUBLIC["pages"]
        first = Mock(links={"next": {"url": "/v2/x/tags/list?last=a"}})
        second = Mock(links={"next": {"url": "https://example.com/steal"}})
        get = Mock(side_effect=[first, second])
        with patch.dict(pages.__globals__, get=get), self.assertRaisesRegex(ValueError, "pagination"):
            list(pages("https://ghcr.io/v2/x/tags/list?n=100", {"Authorization": "test"}))
        self.assertEqual(get.call_count, 2)

    def test_mirror_rejects_traversal_and_incorrect_content(self):
        download = SOURCES["download"]
        data = BytesIO(b"unexpected")
        data.url = "https://example.com/package"
        with tempfile.TemporaryDirectory() as work, patch.dict(download.__globals__, urlopen=Mock(return_value=data)):
            with self.assertRaisesRegex(ValueError, "filename"):
                download("https://example.com", Path(work), "../escape", "0" * 64)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                download("https://example.com", Path(work), "package", "0" * 64)


class PublicationTests(unittest.TestCase):
    def test_release_gates_public_writes_before_each_binary(self):
        jobs = workflow("release")
        for job, gates in (
            ("acceptance", [("fixture", "podman push"), ("candidate", "scripts/publish-image.sh --candidate")]),
            ("release", [("payload", "scripts/publish-image.sh localhost"), ("installer", "sha256sum mertensiaos")]),
        ):
            commands = "\n".join(step.get("run", "") for step in jobs[job]["steps"])
            for stage, binary in gates:
                self.assertLess(commands.index(stage + ' "$DESKTOP"'), commands.index(binary))
            self.assertIn("SOURCE_INDEX_SHA256", commands)
        self.assertIn('installer "$DESKTOP" "$RELEASE_VERSION" "$payload" "$INSTALLER_IMAGE"', commands)
        self.assertIn("release.json EVIDENCE > SHA256SUMS", commands)
        self.assertNotIn("id-token", jobs["acceptance"]["permissions"])

    def test_only_development_jobs_refresh_local_locks(self):
        for name, job in (("ci", "payload"), ("iso-smoke", "install")):
            steps = workflow(name)[job]["steps"]
            commands = [step.get("run", "") for step in steps]
            prepare = next(cmd for cmd in commands if "build-inputs.py refresh" in cmd)
            self.assertIn('jq -er .bundle build-inputs/lock.json)" == local', prepare)
            self.assertLess(prepare.index(" refresh "), prepare.index(" stage "))
            self.assertLess(commands.index(prepare), next(i for i, cmd in enumerate(commands)
                                                         if "build-inputs.py build" in cmd))
        self.assertNotIn("build-inputs.py refresh", (ROOT / ".github/workflows/release.yml").read_text())

    def test_evidence_retries_preserve_previous_attempts(self):
        script = (ROOT / "scripts/publish-evidence.sh").read_text()
        tags = script[script.index("key="):script.index("if skopeo inspect")]
        for stage in ("payload", "installer", "lock"):
            command = f'for GITHUB_RUN_ATTEMPT in 1 2; do\n{tags}echo "$tag"\ndone'
            result = subprocess.check_output(["bash", "-eu", "-c", command], text=True, env={
                "GITHUB_RUN_ID": "42", "stage": stage, "desktop": "gnome", "version": "v1", "repo": "test",
            })
            first, second = result.splitlines()
            self.assertTrue(first.endswith("-42-1"))
            self.assertEqual(second, first[:-1] + "2")
        for step in workflow("release")["release"]["steps"]:
            if "scripts/publish-evidence.sh" in step.get("run", ""):
                self.assertIn("GITHUB_RUN_ID,GITHUB_RUN_ATTEMPT", step["run"])

    def test_refresh_covers_both_editions_before_retention(self):
        steps = workflow("refresh-inputs")["refresh"]["steps"]
        commands = next(s["run"] for s in steps if "build-inputs.py retain" in s.get("run", ""))
        for desktop in ("gnome", "plasma"):
            self.assertLess(commands.index("publish-evidence.sh lock " + desktop), commands.index("build-inputs.py retain"))
        self.assertIn("localhost/mertensiaos:installer-input-refresh", commands)
        for step in workflow("iso-smoke")["install"]["steps"]:
            self.assertNotIn(".iso", step.get("with", {}).get("path", ""))

    def test_public_source_check_rejects_inventory_only_and_requires_verified_files(self):
        check = SOURCES["check"]
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = "skopeo-1-1.src.rpm"
            digest = hashlib.sha256(b"test").hexdigest()
            sums = f"{digest}  {source}\n".encode()
            args = SimpleNamespace(directory=directory, base="https://example.com/sources",
                                   sha256=hashlib.sha256(sums).hexdigest(), retention=False, image="image")
            for name in ("project.tar.gz", "lock.json"):
                (directory / name).write_bytes(b"test")
            lock = {"inputs": {"recipe": {}, "fedora": "45"}, "bundle": "retained"}
            evidence = {"schema": 1, "lock_id": "revision", "commit": "commit", "scope": "images",
                        "status": "check-only", "project_sha256": digest, "lock_sha256": digest,
                        "sources": {"skopeo-1-1.mertensia1.src.rpm": {"kind": "rebuild", "file": source}}}
            manifest = directory / "sources.json"
            manifest.write_text(json.dumps(evidence))

            def response(url, **kwargs):
                data = BytesIO(sums if url.endswith("/SHA256SUMS") else b"test")
                data.url = url
                return data

            collect = Mock(side_effect=lambda records, cache, mirrors, db: [cache / source])
            with patch.dict(SOURCES["BUILD"], read_lock=lambda: lock, recipe=lambda: {},
                            input_id=lambda lock: "revision"), patch.dict(check.__globals__, urlopen=response), \
                    patch.dict(SOURCES["ASSEMBLY"], collect=collect,
                               skopeo_notices=lambda path, out: out.write_bytes(path.read_bytes())), \
                    patch.object(subprocess, "run"):
                with self.assertRaisesRegex(ValueError, "Wrong source inventory"):
                    check(args)
                evidence["status"] = "requires-source-assembly"
                manifest.write_text(json.dumps(evidence))
                check(args)
                collect.assert_called_once()
                delivery = json.loads((directory / "public-sources.json").read_text())
                self.assertEqual(delivery["files"], {source: digest})
                args.sha256 = "0" * 64
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    check(args)

    def test_shared_rpm_is_represented_at_both_retained_paths(self):
        package = {"file": "a.rpm", "rpm": "a", "sha256": "1" * 64}
        lock = {"inputs": {"transactions": {t: {"packages": [package]} for t in ("tools", "desktop")}}}
        inventory = SOURCES["bundle_inventory"](lock, "lock-v")
        self.assertEqual({c["name"] for c in inventory["components"]}, {"/rpms/tools/a.rpm", "/rpms/desktop/a.rpm"})
        self.assertTrue(all(c["hashes"][0]["content"] == package["sha256"] for c in inventory["components"]))

    def test_audit_requires_an_explicit_image(self):
        result = subprocess.run(["python3", "scripts/audit-distribution.py"], cwd=ROOT, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Supply a local", result.stderr)
