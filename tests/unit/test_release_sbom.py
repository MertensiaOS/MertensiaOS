"""Exercise the notice staging and CycloneDX release interface without Podman."""

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SBOM = runpy.run_path(str(ROOT / "scripts/release-sbom.py"))
INVENTORY = runpy.run_path(str(ROOT / "scripts/release-inventory.py"))
INSTALL = runpy.run_path(str(ROOT / "scripts/install-image-files.py"))["install"]
SPINNER = dict(
    NAME="plymouth-theme-spinner",
    ARCH="x86_64",
    VERSION="26",
    RELEASE="1",
    EPOCHNUM="0",
    VENDOR="Fedora Project",
    URL="(none)",
    LICENSE="GPL-2.0-or-later",
    SOURCERPM="plymouth-26-1.src.rpm",
    bundled=[],
)
DIGEST = "a" * 64


class ReleaseSBOMTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)

    def test_notices_survive_both_manifests(self):
        for role in ("payload", "installer"):
            INSTALL(ROOT / f"scripts/{role}-files.json", ROOT, self.directory)
            for path, digest in SBOM["expected_files"]().items():
                installed = self.directory / path.lstrip("/")
                self.assertEqual(
                    hashlib.sha256(installed.read_bytes()).hexdigest(), digest, path
                )
            notices = self.directory / SBOM["LICENSES"].lstrip("/")
            index = (notices / "README.txt").read_text()
            for name in (
                "LICENSE",
                "THIRD_PARTY.md",
                "GPL-2.0-or-later.txt",
                "GPL-3.0-or-later.txt",
                "Apache-2.0.txt",
                "Intel-microcode.txt",
                "shim-COPYRIGHT.txt",
                "MPL-2.0.txt",
            ):
                self.assertIn(name, index)
                self.assertGreater((notices / name).stat().st_size, 500)

    def test_rpm_arrays_and_unknowns(self):
        line = "\x1f".join(
            [
                "qt",
                "2",
                "6",
                "1",
                "x86_64",
                "(none)",
                "qt.src.rpm",
                "(none)",
                "LicenseRef-Test and MIT",
                "bundled(ffmpeg)\t5.1.2\nqt\t6\n",
            ]
        )
        with patch.object(subprocess, "check_output", return_value=line + "\x1e"):
            [row] = INVENTORY["packages"]()
        component = SBOM["rpm_component"](row)
        self.assertNotIn("supplier", component)
        self.assertEqual(component["version"], "2:6-1")
        self.assertEqual(
            component["licenses"], [{"license": {"name": "LicenseRef-Test and MIT"}}]
        )
        [child] = component["components"]
        self.assertEqual((child["name"], child["version"]), ("ffmpeg", "5.1.2"))
        self.assertNotIn("licenses", child)
        self.assertNotIn("licenses", SBOM["rpm_component"](row | {"LICENSE": "(none)"}))
        with patch.object(subprocess, "check_output", return_value="malformed"):
            with self.assertRaises(ValueError):
                INVENTORY["packages"]()

    def fake_podman(self, command, **kwargs):
        if command[1:3] == ["image", "inspect"]:
            labels = {
                "io.github.mertensiaos.desktop": "plasma",
                "io.github.mertensiaos.input-lock": "lock",
            }
            return json.dumps([{"Id": DIGEST, "Config": {"Labels": labels}}])
        self.assertIn("--pull=never", command)
        self.assertIn("--network=none", command)
        self.assertIn("--read-only", command)
        self.assertIn(DIGEST, command)
        request = json.loads(kwargs["input"])
        paths = [
            *request["paths"],
            SBOM["APPLICATIONS"] + "/__init__.py",
            "/usr/share/licenses/qt6-qtwebengine/LICENSE.md",
            "/usr/share/licenses/qt6-qtwebengine/LICENSE.Chromium",
        ]
        if request["role"] == "installer":
            paths.append(SBOM["APPLICATIONS"] + "/installer/__init__.py")
            self.assertNotIn("/tmp/install.conf.in", paths)
        files = dict.fromkeys(paths, DIGEST) | SBOM["expected_files"]()
        files["/theme.png"] = DIGEST
        return json.dumps(
            {
                "packages": [SPINNER],
                "files": files,
                "copies": {"/theme.png": "/spinner.png"},
            }
        )

    def test_cli_both_roles(self):
        cli = [
            "release-sbom.py",
            "--desktop",
            "plasma",
            "--version",
            "v1",
            "--output",
            str(self.directory),
            "--image",
            "payload",
            "--installer-image",
            "live",
        ]
        with (
            patch.object(sys, "argv", cli),
            patch.object(subprocess, "check_output", self.fake_podman),
        ):
            SBOM["main"]()
        for role in ("payload", "installer"):
            bom = json.loads(
                (self.directory / f"mertensiaos-plasma-{role}.cdx.json").read_text()
            )
            self.assertEqual(
                (bom["bomFormat"], bom["specVersion"]), ("CycloneDX", "1.6")
            )
            subject = bom["metadata"]["component"]
            self.assertEqual(subject["bom-ref"], "sha256:" + DIGEST)
            self.assertEqual(subject["version"], "v1")
            self.assertEqual(subject["name"], "mertensiaos-plasma-" + role)
            components = {c["name"]: c for c in bom["components"]}
            self.assertEqual(
                "/usr/bin/mertensia-installer" in components, role == "installer"
            )
            self.assertEqual(
                components["/theme.png"]["licenses"],
                components[SPINNER["NAME"]]["licenses"],
            )
            font = components["/usr/share/fonts/mertensia/Figtree-Variable.ttf"]
            self.assertEqual(font["licenses"][0]["license"]["id"], "OFL-1.1")
            self.assertEqual(components[SBOM["PAM"]]["hashes"][0]["content"], DIGEST)

    def test_wrong_edition_or_tampered_font_notice_fails(self):
        with patch.object(subprocess, "check_output", self.fake_podman):
            with self.assertRaisesRegex(ValueError, "desktop"):
                SBOM["generate"]("gnome", "v1", "payload", "wrong")
        files = SBOM["expected_files"]()
        files["/usr/share/fonts/mertensia/OFL.txt"] = DIGEST
        with self.assertRaisesRegex(ValueError, "OFL.txt"):
            SBOM["verify_files"](files, "gnome", "payload")

    def test_failed_installer_keeps_output_empty(self):
        cli = [
            "release-sbom.py",
            "--desktop",
            "gnome",
            "--version",
            "v1",
            "--output",
            str(self.directory),
            "--image",
            "payload",
            "--installer-image",
            "live",
        ]
        with (
            patch.object(sys, "argv", cli),
            patch.dict(
                SBOM["main"].__globals__,
                generate=unittest.mock.Mock(
                    side_effect=[{"payload": True}, ValueError("bad live image")]
                ),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "bad live image"):
                SBOM["main"]()
        self.assertEqual(list(self.directory.iterdir()), [])
