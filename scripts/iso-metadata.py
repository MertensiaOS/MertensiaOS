#!/usr/bin/python3
"""Normalize container store and filesystem metadata in the installer ISO."""

from datetime import datetime, timezone
import base64
import json
import os
import re
from pathlib import Path
import struct


def normalize_fat(path: Path, epoch: int) -> None:
    image = bytearray(path.read_bytes())
    if image[510:512] != b"\x55\xaa":
        raise ValueError("Expected a raw EFI FAT filesystem")

    def read(offset, width):
        if offset < 0 or offset + width > len(image):
            raise ValueError("Invalid EFI FAT image offset")
        return int.from_bytes(image[offset : offset + width], "little")

    sector = read(11, 2)
    cluster_size = sector * read(13, 1)
    fat = read(14, 2) * sector
    root_size = read(17, 2) * 32
    sectors = read(19, 2) or read(32, 4)
    fat_size = (read(22, 2) or read(36, 4)) * sector
    if (
        sector not in (512, 1024, 2048, 4096)
        or not cluster_size
        or not fat
        or not fat_size
    ):
        raise ValueError("Invalid EFI FAT image geometry")
    root = fat + read(16, 1) * fat_size
    data = root + (root_size + sector - 1) // sector * sector
    clusters = (sectors * sector - data) // cluster_size
    if clusters <= 0 or sectors * sector > len(image):
        raise ValueError("Invalid EFI FAT image size")
    width = 12 if clusters < 4085 else 16 if clusters < 65525 else 32
    mask = 0x0FFFFFFF if width == 32 else (1 << width) - 1
    end = mask - 7

    timestamp = datetime.fromtimestamp(epoch, timezone.utc)
    date = (timestamp.year - 1980) << 9 | timestamp.month << 5 | timestamp.day
    time = timestamp.hour << 11 | timestamp.minute << 5 | timestamp.second // 2
    visited = set()

    def directory(start, size):
        for offset in range(start, start + size, 32):
            first = read(offset, 1)
            if first == 0:
                return False
            attribute = read(offset + 11, 1)
            if first == 0xE5 or attribute == 0x0F:
                continue
            struct.pack_into("<BHHH", image, offset + 13, 0, time, date, date)
            struct.pack_into("<HH", image, offset + 22, time, date)
            if attribute & 0x10 and image[offset : offset + 11].rstrip() not in (
                b".",
                b"..",
            ):
                cluster = read(offset + 26, 2)
                if width == 32:
                    cluster |= read(offset + 20, 2) << 16
                cluster_directory(cluster)
        return True

    def cluster_directory(cluster):
        while cluster < end:
            if not 2 <= cluster <= clusters + 1 or cluster in visited:
                raise ValueError("Invalid EFI FAT directory chain")
            visited.add(cluster)
            if not directory(data + (cluster - 2) * cluster_size, cluster_size):
                return
            entry = read(fat + cluster * width // 8, 2 if width != 32 else 4)
            cluster = (entry >> (4 if width == 12 and cluster % 2 else 0)) & mask

    if width == 32:
        cluster_directory(read(44, 4))
    else:
        directory(root, root_size)
    path.write_bytes(image)


def normalize_tree_times(tree: Path, epoch: int) -> None:
    # Xorriso uses the source mtime for file and directory timestamps in the ISO.
    # Normalize the entire input tree, including the root directory and symlinks.
    for path in tree.rglob("*"):
        os.utime(path, (epoch, epoch), follow_symlinks=False)
    os.utime(tree, (epoch, epoch))


def normalize_store(store: Path, epoch: int) -> None:
    """Stabilize the fresh, offline containers/storage overlay store.

    Only rewrite storage bookkeeping. Keep image manifests, layer diffs and
    tar-split metadata untouched so containers/image can export the payload.
    """
    overlay = store / "overlay"
    index = store / "overlay-layers/layers.json"
    layers = json.loads(index.read_bytes())
    links = {}
    for layer in layers:
        layer_id = layer["id"]
        if not re.fullmatch(r"[0-9a-f]{64}", layer_id):
            raise ValueError("Invalid overlay layer ID")
        old = (overlay / layer_id / "link").read_text()
        if not re.fullmatch(r"[A-Z2-7]{26}", old) or old in links:
            raise ValueError("Invalid overlay link ID")
        if os.readlink(overlay / "l" / old) != f"../{layer_id}/diff":
            raise ValueError("Unexpected overlay link target")
        # Match the overlay driver's short base32 IDs and mount option length.
        links[old] = base64.b32encode(bytes.fromhex(layer_id)).decode("ascii")[:26]
        layer["created"] = datetime.fromtimestamp(epoch, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    if not links or len(set(links.values())) != len(links):
        raise ValueError("Missing or colliding overlay layers")
    for old in links:
        (overlay / "l" / old).unlink()
    for layer in layers:
        directory = overlay / layer["id"]
        link = directory / "link"
        new = links[link.read_text()]
        (overlay / "l" / new).symlink_to(f"../{directory.name}/diff")
        link.write_text(new)
        lower = directory / "lower"
        if lower.exists():
            parents = lower.read_text().split(":")
            lower.write_text(
                ":".join("l/" + links[parent.removeprefix("l/")] for parent in parents)
            )
    index.write_text(json.dumps(layers, separators=(",", ":")))
    # A fresh store has no readers. Drop the random last-writer tokens.
    for lock in ("overlay-images/images.lock", "overlay-layers/layers.lock"):
        (store / lock).write_bytes(b"")


def check_live_tree(tree: Path) -> None:
    # Whiteouts in the embedded container store are legitimate. In the
    # assembled live OS they can break D-Bus or leave removed binaries behind.
    for directory in ("usr", "etc"):
        marker = next((tree / directory).rglob(".wh.*"), None)
        if marker is not None:
            raise ValueError(f"Unapplied container whiteout in live image: {marker}")


def main():
    import osbuild.api

    args = osbuild.api.arguments()
    tree = Path(args["tree"])
    epoch = int(os.environ["SOURCE_DATE_EPOCH"])
    if args["options"].get("store"):
        check_live_tree(tree)
        normalize_store(tree / "var/lib/containers/storage", epoch)
        return
    normalize_fat(tree / "images/efiboot.img", epoch)
    discinfo = tree / ".discinfo"
    _, content = discinfo.read_text().split("\n", 1)
    discinfo.write_text(f"{epoch}.0\n{content}")
    normalize_tree_times(tree, epoch)


if __name__ == "__main__":
    main()
