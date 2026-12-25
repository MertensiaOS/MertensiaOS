"""ISO timestamp normalization preserves the filesystem contents."""

import argparse
import base64
import json
import os
import re
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest


STAGE = Path(__file__).resolve().parents[2] / "scripts/iso-metadata.py"
stage = runpy.run_path(str(STAGE))
normalize_store = stage["normalize_store"]
normalize_fat = stage["normalize_fat"]
normalize_tree_times = stage["normalize_tree_times"]
prepare_manifest = runpy.run_path(str(STAGE.with_name("iso-osbuild.py")))[
    "prepare_manifest"
]


def fat_fixture(timestamp: int) -> bytes:
    image = bytearray(5 * 512)
    struct.pack_into("<HBHBHHBHHH", image, 11, 512, 1, 1, 1, 16, 5, 0xF8, 1, 1, 1)
    image[510:512] = b"\x55\xaa"

    def entry(offset, name, attributes, cluster):
        image[offset : offset + 11] = name
        image[offset + 11] = attributes
        struct.pack_into(
            "<BHHH", image, offset + 13, 1, timestamp, timestamp, timestamp
        )
        struct.pack_into("<HHH", image, offset + 22, timestamp, timestamp, cluster)

    entry(1024, b"EFI        ", 0x10, 2)
    entry(1536, b".          ", 0x10, 2)
    entry(1568, b"BOOTX64 EFI", 0x20, 3)
    image[2048:2054] = b"loader"
    return bytes(image)


class IsoMetadataTests(unittest.TestCase):
    def test_sealed_uki_checks_both_verity_arguments(self):
        check = runpy.run_path(str(STAGE.with_name("build-uki-prototype.py")))[
            "require_strict_verity"
        ]
        digest = b"a" * 128
        strict = b"composefs.digest=v1-sha512-12:" + digest
        fallback = b"composefs=" + digest
        check(b"root=gpt-auto " + strict + b" " + fallback + b"\0")
        for arguments in (
            fallback,
            strict + b" composefs=?" + digest,
            strict + b" " + strict,
            strict.replace(b":", b":?", 1),
            strict + b" composefs",
            b"-- " + strict,
            strict + b' "composefs=?"' + digest,
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaisesRegex(ValueError, "must require fs-verity"):
                    check(arguments)

    def test_sealed_uki_requires_two_distinct_signed_pcr11_policies(self):
        verify = runpy.run_path(str(STAGE.with_name("build-uki-prototype.py")))[
            "verify_pcr_policies"
        ]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            key = work / "key"
            public = work / "public"
            subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True)
            subprocess.run(
                ["openssl", "pkey", "-in", key, "-pubout", "-out", public], check=True
            )

            def signed(value):
                policy = bytes([value]) * 32
                signature = subprocess.check_output(
                    ["openssl", "dgst", "-sha256", "-sign", key], input=policy
                )
                return {
                    "pcrs": [11],
                    "pol": policy.hex(),
                    "sig": base64.b64encode(signature).decode(),
                }

            def check(*entries):
                verify(json.dumps({"sha256": entries}).encode(), public, work)

            first, second = signed(1), signed(2)
            check(first, second)
            with self.assertRaises(ValueError):
                check(first)
            with self.assertRaises(ValueError):
                check(first, first)
            with self.assertRaises(ValueError):
                check(first, dict(second, pcrs=[7]))
            with self.assertRaises(subprocess.CalledProcessError):
                check(first, dict(second, sig=first["sig"]))

    def test_uki_rejects_an_empty_embedded_command_line(self):
        build = runpy.run_path(str(STAGE.with_name("build-uki-prototype.py")))["build"]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            cmdline = work / "cmdline"
            cmdline.write_text(" \n", encoding="utf-8")
            args = argparse.Namespace(
                output=work / "uki", sealed_root=None, cmdline=cmdline
            )
            with self.assertRaisesRegex(
                ValueError, "requires a nonempty kernel command line"
            ):
                build(args)
            self.assertFalse(args.output.exists())

    def test_uki_sealing_rejects_private_keys_and_outputs_inside_the_rootfs(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            rootfs = work / "rootfs"
            rootfs.mkdir()
            for key, output in (
                (rootfs / "private.key", work / "output"),
                (work / "private.key", rootfs / "output"),
            ):
                with self.subTest(key=key, output=output):
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(STAGE.with_name("build-uki-prototype.py")),
                            "--sealed-root",
                            str(rootfs),
                            "--kernel-directory",
                            str(work / "kernel"),
                            "--secure-boot-certificate",
                            str(work / "certificate.pem"),
                            "--secure-boot-key",
                            str(key),
                            "--pcr-key",
                            str(work / "policy.key"),
                            "--output",
                            str(output),
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(
                        "keep signing keys and output outside the rootfs", result.stderr
                    )
                    self.assertFalse(output.exists())

    def test_uki_rejects_a_hard_link_to_a_private_key_as_an_initramfs(self):
        build = runpy.run_path(str(STAGE.with_name("build-uki-prototype.py")))["build"]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            cmdline = work / "cmdline"
            cmdline.write_text("root=gpt-auto\n", encoding="utf-8")
            private = work / "pcr.key"
            private.touch()
            initramfs = work / "initramfs.img"
            os.link(private, initramfs)
            args = argparse.Namespace(
                output=work / "uki",
                sealed_root=None,
                cmdline=cmdline,
                secure_boot_key=private,
                pcr_key=private,
                initramfs=initramfs,
                kernel=None,
                os_release=None,
                stub=None,
                bootloader=None,
                shim=None,
                mok_manager=None,
            )
            with self.assertRaisesRegex(
                ValueError, "private signing key cannot also be an embedded boot input"
            ):
                build(args)
            self.assertFalse(args.output.exists())

    def test_manifest_labels_the_live_root_after_embedding_the_payload(self):
        build_stages = [{"type": "org.osbuild.selinux", "options": {}}]
        live_stages = [
            {"type": "org.osbuild.container-deploy"},
            {
                "type": "org.osbuild.skopeo",
                "options": {"destination": {"type": "containers-storage"}},
            },
        ]
        copy = {
            "type": "org.osbuild.copy",
            "options": {
                "paths": [
                    {
                        "from": "input://tree/lib/modules/7.3.8-300.fc45.x86_64/initramfs.img",
                        "to": "tree:///images/pxeboot/initrd.img",
                    }
                ]
            },
        }
        squash = {
            "type": "org.osbuild.squashfs",
            "options": {"exclude_paths": ["boot/efi/.*"]},
        }
        manifest = {
            "version": "2",
            "pipelines": [
                {"name": "build", "stages": build_stages},
                {"name": "os-tree", "stages": live_stages},
                {
                    "name": "bootiso-tree",
                    "stages": [
                        copy,
                        squash,
                        {"type": "org.osbuild.mkfs.fat"},
                        {"type": "org.osbuild.discinfo"},
                    ],
                },
            ],
        }

        prepare_manifest(manifest, 946684800, "recipe")

        exclusions = squash["options"]["exclude_paths"]
        self.assertEqual(exclusions[0], "boot/efi/.*")
        pattern = exclusions[1].split("/")
        self.assertEqual(pattern[:3], ["usr", "lib", "modules"])
        self.assertTrue(re.search(pattern[3], "7.3.8-300.fc45.x86_64"))
        self.assertFalse(re.search(pattern[3], "7.3.8-300.fc45.x86_64-extra"))
        self.assertTrue(re.search(pattern[4], "initramfs.img"))
        self.assertFalse(re.search(pattern[4], "initramfs.img.bak"))
        self.assertEqual(len(build_stages), 1)
        self.assertEqual(
            live_stages[1]["options"]["destination"], {"type": "containers-storage"}
        )
        self.assertEqual(
            live_stages[2],
            {
                "type": "org.mertensia.iso-metadata",
                "options": {"recipe": "recipe", "store": True},
            },
        )
        self.assertEqual(
            live_stages[3],
            {
                "type": "org.osbuild.selinux",
                "options": {
                    "file_contexts": "etc/selinux/targeted/contexts/files/file_contexts",
                    "exclude_paths": ["/sysroot"],
                },
            },
        )

    def test_live_whiteouts_fail_before_packaging_but_payload_layers_are_opaque(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layer = root / "var/lib/containers/storage/overlay/layer/diff"
            layer.mkdir(parents=True)
            (layer / ".wh.file").touch()
            stage["check_live_tree"](root)
            conf = root / "usr/share/dbus-1/system.d/.wh.org.freedesktop.Passim.conf"
            conf.parent.mkdir(parents=True)
            conf.touch()
            with self.assertRaisesRegex(ValueError, "whiteout"):
                stage["check_live_tree"](root)

    def test_missing_boot_copy_does_not_strip_the_initramfs(self):
        exclude = runpy.run_path(str(STAGE.with_name("iso-osbuild.py")))[
            "exclude_live_initramfs"
        ]
        squash = {"type": "org.osbuild.squashfs", "options": {"exclude_paths": []}}
        with self.assertRaisesRegex(SystemExit, "initramfs copy"):
            exclude([squash])
        self.assertEqual(squash["options"]["exclude_paths"], [])

    def test_store_is_repeatable_and_preserves_layer_data_and_lower_order(self):
        def fixture(store, names):
            layers = []
            overlay = store / "overlay"
            (overlay / "l").mkdir(parents=True)
            for i, name in enumerate(names):
                layer_id = str(i) * 64
                layer = overlay / layer_id
                (layer / "diff").mkdir(parents=True)
                (layer / "diff/link").write_text("payload")
                (layer / "link").write_text(name)
                (overlay / "l" / name).symlink_to(f"../{layer_id}/diff")
                if i:
                    (layer / "lower").write_text(
                        ":".join("l/" + n for n in reversed(names[:i]))
                    )
                layers.append({"id": layer_id, "created": name, "diff-size": 42})
            for kind in ("layers", "images"):
                directory = store / f"overlay-{kind}"
                directory.mkdir()
                (directory / f"{kind}.lock").write_text(names[0])
            (store / "overlay-layers/layers.json").write_text(json.dumps(layers))

        def snapshot(store):
            return {
                p.relative_to(store): os.readlink(p)
                if p.is_symlink()
                else p.read_bytes()
                for p in store.rglob("*")
                if p.is_symlink() or p.is_file()
            }

        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / "a", Path(directory) / "b"
            for store, names in ((first, "ABC"), (second, "DEF")):
                fixture(store, [c * 26 for c in names])
                normalize_store(store, 946684800)
                overlay = store / "overlay"
                lower = (overlay / ("2" * 64) / "lower").read_text().split(":")
                self.assertEqual(
                    [(overlay / name).resolve() for name in lower],
                    [overlay / (c * 64) / "diff" for c in "10"],
                )
                self.assertEqual((overlay / lower[0] / "link").read_text(), "payload")
                self.assertEqual(
                    json.loads((store / "overlay-layers/layers.json").read_text())[0],
                    {
                        "id": "0" * 64,
                        "created": "2000-01-01T00:00:00Z",
                        "diff-size": 42,
                    },
                )
            self.assertEqual(snapshot(first), snapshot(second))
            normalize_store(first, 946684800)
            self.assertEqual(snapshot(first), snapshot(second))
            link = first / "overlay" / ("0" * 64) / "link"
            link.write_text("../unexpected")
            with self.assertRaisesRegex(ValueError, "Invalid overlay link"):
                normalize_store(first, 946684800)

    def test_iso_tree_timestamps_include_directories_and_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory) / "iso"
            boot = tree / "boot"
            boot.mkdir(parents=True)
            loader = boot / "loader"
            loader.write_bytes(b"loader")
            outside = Path(directory) / "outside"
            outside.touch()
            link = tree / "link"
            link.symlink_to(outside)
            os.utime(outside, (1, 1))
            os.utime(loader, (2, 2))

            epoch = 946684800
            normalize_tree_times(tree, epoch)

            for path in (tree, boot, loader, link):
                self.assertEqual(path.lstat().st_mtime, epoch)
            self.assertEqual(outside.stat().st_mtime, 1)
            self.assertEqual(loader.read_bytes(), b"loader")

    def test_fat_directory_timestamps_are_normalized_without_touching_file_data(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("a.img", "b.img")]
            for stamp, path in zip((1, 2), paths, strict=True):
                path.write_bytes(fat_fixture(stamp))
                normalize_fat(path, 946684800)
            normalized = paths[0].read_bytes()
            self.assertEqual(normalized, paths[1].read_bytes())
            self.assertEqual(normalized[2048:2054], b"loader")
            self.assertEqual(normalized[1568:1579], b"BOOTX64 EFI")
