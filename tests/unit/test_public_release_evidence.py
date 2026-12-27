from pathlib import Path
import runpy
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]


def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / (name + ".yml")).read_text())[
        "jobs"
    ]


class PublicationTests(unittest.TestCase):
    def test_only_production_publishes_release_evidence(self):
        jobs = workflow("release")
        acceptance = str(jobs["acceptance"]["steps"])
        self.assertNotIn("publish-evidence.sh", acceptance)
        self.assertNotIn("id-token", jobs["acceptance"]["permissions"])
        commands = "\n".join(step.get("run", "") for step in jobs["release"]["steps"])
        self.assertLess(
            commands.index("publish-evidence.sh payload"),
            commands.index("scripts/publish-image.sh localhost"),
        )
        commands = "\n".join(
            step.get("run", "") for step in jobs["publish_sealed_gnome"]["steps"]
        )
        self.assertLess(
            commands.index("publish-evidence.sh installer"),
            commands.index("release.json EVIDENCE > SHA256SUMS"),
        )

    def test_only_development_jobs_refresh_local_locks(self):
        for name, job in (("ci", "payload"), ("iso-smoke", "install")):
            steps = workflow(name)[job]["steps"]
            commands = [step.get("run", "") for step in steps]
            prepare = next(cmd for cmd in commands if "build-inputs.py refresh" in cmd)
            self.assertIn('jq -er .bundle build-inputs/lock.json)" == local', prepare)
            self.assertLess(prepare.index(" refresh "), prepare.index(" stage "))
            self.assertLess(
                commands.index(prepare),
                next(
                    i
                    for i, cmd in enumerate(commands)
                    if "build-inputs.py build" in cmd
                ),
            )
        self.assertNotIn(
            "build-inputs.py refresh",
            (ROOT / ".github/workflows/release.yml").read_text(),
        )

    def test_evidence_retries_preserve_previous_attempts(self):
        script = (ROOT / "scripts/publish-evidence.sh").read_text()
        tags = script[script.index("key=") : script.index("if skopeo inspect")]
        for stage in ("payload", "installer"):
            command = f'for GITHUB_RUN_ATTEMPT in 1 2; do\n{tags}echo "$tag"\ndone'
            result = subprocess.check_output(
                ["bash", "-eu", "-c", command],
                text=True,
                env={
                    "GITHUB_RUN_ID": "42",
                    "stage": stage,
                    "desktop": "gnome",
                    "version": "v1",
                    "repo": "test",
                },
            )
            first, second = result.splitlines()
            self.assertTrue(first.endswith("-42-1"))
            self.assertEqual(second, first[:-1] + "2")
        for step in workflow("release")["release"]["steps"]:
            if "scripts/publish-evidence.sh" in step.get("run", ""):
                self.assertIn("GITHUB_RUN_ID,GITHUB_RUN_ATTEMPT", step["run"])

    def test_refresh_retains_verified_bundle_without_publishing_extra_images(self):
        steps = workflow("refresh-inputs")["refresh"]["steps"]
        commands = "\n".join(step.get("run", "") for step in steps)
        self.assertLess(
            commands.index("build-inputs.py refresh"),
            commands.index("build-inputs.py retain"),
        )
        self.assertNotIn("publish-evidence.sh", commands)
        self.assertNotIn("check-brave.py", commands)

    def test_plasma_development_media_is_available_after_smoke_test(self):
        steps = workflow("iso-smoke")["install"]["steps"]
        (upload,) = [
            step
            for step in steps
            if step.get("with", {}).get("name") == "mertensiaos-plasma-development"
        ]
        self.assertIn("mertensiaos-plasma-installer.iso", upload["with"]["path"])
        self.assertIn("SHA256SUMS", upload["with"]["path"])
        self.assertIn("matrix.desktop == 'plasma'", upload["if"])

    def test_shared_rpm_is_represented_at_both_retained_paths(self):
        package = {"file": "a.rpm", "rpm": "a", "sha256": "1" * 64}
        lock = {
            "inputs": {
                "transactions": {
                    t: {"packages": [package]} for t in ("tools", "desktop")
                }
            }
        }
        capture = runpy.run_path(str(ROOT / "scripts/release-sources.py"))
        inventory = capture["bundle_inventory"](lock, "lock-v")
        self.assertEqual(
            {c["name"] for c in inventory["components"]},
            {"/rpms/tools/a.rpm", "/rpms/desktop/a.rpm"},
        )
        self.assertTrue(
            all(
                c["hashes"][0]["content"] == package["sha256"]
                for c in inventory["components"]
            )
        )

    def test_audit_requires_an_explicit_image(self):
        result = subprocess.run(
            ["python3", "scripts/audit-distribution.py"], cwd=ROOT, capture_output=True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Supply a local", result.stderr)
