"""ISO timestamp normalization preserves the filesystem contents."""

import os
from pathlib import Path
import runpy
import struct
import tempfile
import unittest


STAGE = Path(__file__).resolve().parents[2] / "scripts/iso-metadata.py"
stage = runpy.run_path(str(STAGE))
normalize_fat = stage["normalize_fat"]
normalize_tree_times = stage["normalize_tree_times"]


def fat_fixture(timestamp: int) -> bytes:
    image = bytearray(5 * 512)
    struct.pack_into("<HBHBHHBHHH", image, 11, 512, 1, 1, 1, 16, 5, 0xF8, 1, 1, 1)
    image[510:512] = b"\x55\xaa"

    def entry(offset, name, attributes, cluster):
        image[offset:offset + 11] = name
        image[offset + 11] = attributes
        struct.pack_into("<BHHH", image, offset + 13, 1, timestamp, timestamp, timestamp)
        struct.pack_into("<HHH", image, offset + 22, timestamp, timestamp, cluster)

    entry(1024, b"EFI        ", 0x10, 2)
    entry(1536, b".          ", 0x10, 2)
    entry(1568, b"BOOTX64 EFI", 0x20, 3)
    image[2048:2054] = b"loader"
    return bytes(image)


class IsoMetadataTests(unittest.TestCase):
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
