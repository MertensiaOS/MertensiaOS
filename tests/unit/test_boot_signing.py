"""Exercise the release key boundary with disposable RSA keys."""

import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]


class BootSigningTests(unittest.TestCase):
    def test_workflow_scopes_keys_to_signing(self):
        workflow = yaml.load(
            (ROOT / ".github/workflows/boot-signing.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch", "workflow_call"})
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        job = workflow["jobs"]["sign"]
        self.assertIn("github.ref == 'refs/heads/main'", job["if"])
        self.assertEqual(job["environment"], "boot-signing")
        self.assertEqual(job["needs"], "sealed_install")
        gate = workflow["jobs"]["sealed_install"]
        self.assertNotIn("environment", gate)
        self.assertNotIn("secrets.", str(gate))
        self.assertIn("--sealed", str(gate))
        self.assertIn("verify-sealed-archive.sh", str(job["steps"][-2]))
        steps = job["steps"]
        secret_steps = [step for step in steps if "secrets." in str(step)]
        self.assertEqual(len(secret_steps), 1)
        sign = secret_steps[0]
        self.assertIn("sign-boot-candidate.sh", sign["run"])
        verify = steps[steps.index(sign) - 1]["run"]
        self.assertIn('verify-release.sh "$image"', verify)
        self.assertNotIn("--fixture", verify)
        self.assertIn("ghcr.io/mertensiaos/mertensiaos@$DIGEST", verify)
        for path in (ROOT / ".github/workflows").glob("*.y*ml"):
            if path.name != "boot-signing.yml":
                self.assertNotIn("MERTENSIA_SECURE_BOOT_KEY_B64", path.read_text())
                self.assertNotIn("MERTENSIA_PCR_KEY_B64", path.read_text())

    def test_sign_only_successfully_published_digests(self):
        jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())[
            "jobs"
        ]
        for edition, source in (("gnome", "release"), ("plasma", "release_plasma")):
            job = jobs[f"seal_{edition}"]
            self.assertEqual(job["needs"], source)
            self.assertIn(f"needs.{source}.result == 'success'", job["if"])
            self.assertEqual(job["permissions"], {"contents": "read"})
            self.assertNotIn("secrets", job)
            self.assertEqual(job["uses"], "./.github/workflows/boot-signing.yml")
            self.assertEqual(
                jobs[source]["outputs"]["published_digest"],
                "${{ steps.publish.outputs.digest }}",
            )
            self.assertEqual(
                job["with"]["digest"],
                "${{ needs." + source + ".outputs.published_digest }}",
            )

    def test_only_verified_sealed_digest_reaches_installer_and_updater(self):
        jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())[
            "jobs"
        ]
        for desktop in ("gnome", "plasma"):
            gate = jobs["verify_" + desktop]
            self.assertIn("seal_" + desktop, gate["needs"])
            self.assertNotIn("id-token", gate["permissions"])
            self.assertNotIn("environment", gate)
            self.assertIn("sha256sum -c", str(gate["steps"]))
            self.assertIn("test-sealed-release.sh", str(gate["steps"]))
            publish = jobs["publish_sealed_" + desktop]
            self.assertEqual(publish["environment"], "release")
            self.assertIn("verify_" + desktop, publish["needs"])
            self.assertIn("seal_" + desktop, publish["needs"])
            self.assertEqual(
                publish["env"]["SIGNED_DIGEST"],
                "${{ needs.seal_" + desktop + ".outputs.manifest_digest }}",
            )
            self.assertEqual(
                publish["env"]["TESTED_DIGEST"],
                "${{ needs.verify_" + desktop + ".outputs.digest }}",
            )
            commands = "\n".join(step.get("run", "") for step in publish["steps"])
            self.assertLess(
                commands.index('[[ "$TESTED_DIGEST" == "$SIGNED_DIGEST" ]]'),
                commands.index("publish-image.sh --sealed"),
            )
            self.assertLess(
                commands.index("publish-image.sh --sealed"),
                commands.index("MERTENSIA_BOOT_LAYOUT=sealed-composefs"),
            )
            self.assertLess(
                commands.index("sha256sum --check SHA256SUMS"),
                commands.index("release-channel.py latest"),
            )
            self.assertIn("${prefix}latest", commands)

    def test_sealed_gate_exports_only_a_passing_manifest(self):
        source = "sha256:" + "a" * 64
        previous = "sha256:" + "b" * 64
        digest = "sha256:" + hashlib.sha256(b"manifest").hexdigest()
        for baseline, success in (
            ("initial", True),
            (previous, True),
            (previous, False),
        ):
            with (
                self.subTest(baseline=baseline, success=success),
                tempfile.TemporaryDirectory() as directory,
            ):
                work = Path(directory)
                archive = work / "archive"
                archive.mkdir()
                (archive / "SOURCE").write_text(
                    "ghcr.io/mertensiaos/mertensiaos@" + source
                )
                output = work / "outputs"
                # Stub every external service and privileged invocation. The
                # real script still computes the digest and builds both CLIs.
                stubs = """
sudo() {
    printf '%s\\n' "$*" >> "$RUNNER_TEMP/calls"
    if [[ "$1" == podman && "$*" == *upgrade-baseline* ]]; then echo "plasma-latest@$PREVIOUS"; return; fi
    if [[ "$1" == podman ]]; then printf Y2VydA==; fi
    if [[ "$2" == scripts/test-iso.sh ]]; then return "$VM_EXIT"; fi
    return 0
}
python3() { echo "channel=plasma-latest"; echo "digest=$PREVIOUS"; }
cosign() { printf public > "$RUNNER_TEMP/sealed-key.pub"; }
skopeo() { printf manifest; }
openssl() { cat >/dev/null; }
source scripts/test-sealed-release.sh
"""
                result = subprocess.run(
                    ["bash", "-c", stubs],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    env=dict(
                        os.environ,
                        RUNNER_TEMP=directory,
                        PREVIOUS=baseline,
                        VM_EXIT="0" if success else "1",
                        GITHUB_OUTPUT=str(output),
                        GITHUB_RUN_ID="21",
                        GITHUB_RUN_ATTEMPT="1",
                        DESKTOP="plasma",
                        SOURCE_DIGEST=source,
                    ),
                )
                self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
                self.assertEqual(output.exists(), success)
                if success:
                    self.assertIn("digest=" + digest, output.read_text())
                    self.assertIn("previous=" + baseline, output.read_text())
                command = (work / "calls").read_text().splitlines()[-1]
                self.assertIn("--graphical-boot", command)
                if baseline == "initial":
                    self.assertIn(
                        "--sealed-payload localhost/mertensiaos:sealed", command
                    )
                    self.assertIn(":plasma-latest", command)
                else:
                    self.assertIn(
                        "--sealed-payload localhost/mertensiaos:previous", command
                    )
                    self.assertIn(
                        "--automatic-update-image ghcr.io/mertensiaos/mertensiaos-integration:sealed-21-1-plasma",
                        command,
                    )
                    self.assertIn(
                        "--upgrade-image ghcr.io/mertensiaos/mertensiaos-integration@"
                        + digest,
                        command,
                    )

    def test_disposable_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            script = work / "sign-boot-candidate.sh"
            shutil.copy(ROOT / "scripts" / script.name, script)
            (work / "seal-payload.sh").write_text(
                """set -eu
dirname "$5" > keydir
test "$(stat -c %a "$6")" = 600
test "$(stat -c %a "$7")" = 600
test -s "$5" && test -s "$6" && test -s "$7"
test ! -f fail
"""
            )

            def openssl(*args):
                return subprocess.run(
                    ["openssl", *args], cwd=work, capture_output=True, check=True
                ).stdout

            keys = work / "keys"
            generate = ["bash", ROOT / "scripts/generate-boot-keys.sh", keys]
            env = {**os.environ, "CI": ""}
            subprocess.run(generate, env=env, check=True, capture_output=True)
            self.assertEqual(keys.stat().st_mode & 0o777, 0o700)
            for key in ("mok.key", "pcr.key"):
                self.assertEqual((keys / key).stat().st_mode & 0o777, 0o600)
            self.assertNotEqual(
                subprocess.run(generate, env=env, capture_output=True).returncode, 0
            )
            cert = (keys / "mok.pem").read_bytes()
            pin = hashlib.sha256(
                openssl("pkey", "-in", "keys/pcr.key", "-pubout")
            ).hexdigest()
            mok, pcr = [(keys / key).read_bytes() for key in ("mok.key", "pcr.key")]
            marker = work / "keydir"

            def invoke(first, second, expected=pin):
                marker.unlink(missing_ok=True)
                data = [base64.b64encode(item) for item in (cert, first, second)]
                result = subprocess.run(
                    ["bash", script, "efi", expected],
                    cwd=work,
                    input=b"\n".join(data) + b"\n",
                    capture_output=True,
                )
                output = result.stdout + result.stderr
                self.assertNotIn(b"PRIVATE KEY", output)
                for value in filter(None, data[1:]):
                    self.assertNotIn(value, output)
                if marker.exists():
                    self.assertFalse(Path(marker.read_text().strip()).exists())
                return result.returncode

            self.assertEqual(invoke(mok, pcr), 0)
            self.assertTrue(marker.exists())
            for first, second, expected in (
                (pcr, mok, pin),
                (mok, mok, pin),
                (mok, pcr, "0" * 64),
                (mok, b"", pin),
            ):
                self.assertNotEqual(invoke(first, second, expected), 0)
                self.assertFalse(marker.exists())
            (work / "fail").touch()
            self.assertNotEqual(invoke(mok, pcr), 0)
            self.assertTrue(marker.exists())
