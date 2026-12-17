#!/usr/bin/env python3
"""Inspect the two signed Brave RPMs without installing or running them."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RPM = runpy.run_path(str(ROOT / "scripts/locked-rpms.py"))
KEY = ROOT / "system/config/brave/brave-core.asc"
ORIGIN = "opt/brave.com/brave-origin"
DESKTOP = ("brave-origin.desktop", "com.brave.Origin.desktop")
# Re-review these together with docs/brave.md on a package change.
PACKAGES = {
    "brave-origin-1.101.63-1.x86_64.rpm": "25d52318c3a56b4cd8baaa318fe0254f48fd826a227bbef08cf598cfdf2823ce",
    "brave-keyring-1.19-1.noarch.rpm": "f416dcf7f3c0c6c26c2c3c915e733ba2a93ae0cf21686b1bfc18fcae8907256b",
}
CORE = "c144fb58e523f3bc40fc4c79ab9b306fc0416063"
CHROMIUM = "feb46ee808abee961e9321277b70b55697d3f8ad"
CREDITS = "c4ed47978295db0dd79961a01ec58576e13199eae7e8716bc03a5aab0a15f98e"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def packages(inputs, directory):
    items = [item for item in inputs["transactions"]["brave"]["packages"]
             if item["rpm"].split("\t")[0] in ("brave-origin", "brave-keyring")]
    require(len(items) == 2 and {i["file"]: i["sha256"] for i in items} == PACKAGES,
            "Brave RPMs changed or missing, review sources and notices")
    for inventory in ("common_inventory", "payload_inventory", "plasma_inventory"):
        for item in items:
            require(item["rpm"] in inputs[inventory], f"{inventory} missing {item['file']}")
    paths = [directory.resolve() / item["file"] for item in items]
    require(hashlib.sha256(KEY.read_bytes()).hexdigest() ==
            "7217eabee85a963a3bd108eb30c1cb4ec87bee863956062188a63ec7b2b22edb", "Review Brave key")
    for item, path in zip(items, paths):
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"], f"Wrong digest for {path}")
    RPM["check_signatures"](paths, KEY)
    # Signatures were checked against only the project key. Never consult the host RPM database.
    with tempfile.TemporaryDirectory() as db:
        for item, path in zip(items, paths):
            row = RPM["output"]("rpm", "--dbpath", db, "--nosignature", "-qp", "--qf", RPM["QUERY"], path)
            require(row == item["rpm"], f"Wrong identity for {path}")
    return {item["rpm"].split("\t")[0]: path for item, path in zip(items, paths)}


def extract(path, directory, files):
    with subprocess.Popen(["rpm2cpio", path], stdout=subprocess.PIPE) as rpm:
        with rpm.stdout:
            subprocess.run(["cpio", "-id", "--quiet", "--no-absolute-filenames", "--no-preserve-owner",
                            *("./" + name for name in files)], cwd=directory, stdin=rpm.stdout, check=True)
    require(rpm.returncode == 0, f"Failed to read {path}")
    for name in files:
        require((directory / name).is_file(), f"Missing {name}")


def credits(pak):
    # Chromium DataPack v5 has a 12-byte header and (id, offset) pairs
    # followed by a sentinel. Compressed entries have a 6-byte size.
    import brotli
    version, _, count, _ = struct.unpack_from("<IB3xHH", pak)
    require(version == 5, "Unrecognized Chromium DataPack")
    for i in range(count):
        _, start, _, end = struct.unpack_from("<HIHI", pak, 12 + i * 6)
        data = pak[start:end]
        if data.startswith(b"\x1e\x9b"):
            size = int.from_bytes(data[2:8], "little")
            data = brotli.decompress(data[8:])
            require(len(data) == size, "Truncated DataPack entry")
        if hashlib.sha256(data).hexdigest() == CREDITS:
            return data
    raise ValueError("Reviewed credits missing or changed")


def launcher(data):
    prefix = b"Exec=/usr/bin/brave-origin-stable"
    require([line for line in data.splitlines() if line.startswith(b"Exec=")] ==
            [prefix + suffix for suffix in (b" %U", b"", b" --incognito")], "Review desktop actions")
    return data.replace(b"\n" + prefix, b"\n" + prefix + b" --skip-origin-startup-dialog")


def inspect(directory, image):
    browser = directory / ORIGIN
    with (browser / "brave").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as exe:
        for revision in (CORE, CHROMIUM):
            require(exe.find(revision.encode()) >= 0, f"Missing embedded revision {revision}")
    license_text = (browser / "LICENSE").read_bytes()
    require(license_text.startswith(b"Mozilla Public License Version 2.0"), "Missing MPL")
    notices = credits((browser / "resources.pak").read_bytes())
    supplement = (ROOT / "docs/brave-openh264rs.txt").read_bytes()
    require(hashlib.sha256(supplement).hexdigest() ==
            "5bf95bf24bb70ad7a942ce25849c91b3d756ce2821e8f895089bd3858abc1dfa", "Review OpenH264rs notices")
    output = {"LICENSE": license_text, "credits.html": notices, "brave-openh264rs.txt": supplement,
              "brave-sources.md": (ROOT / "docs/brave-sources.md").read_bytes()}
    for name in DESKTOP:
        path = Path("usr/share/applications") / name
        output[name + ".original"] = (directory / path).read_bytes()
        output[name + ".configured"] = launcher(output[name + ".original"])
        if image:
            require((image / path).read_bytes() == output[name + ".configured"], f"Unexpected changes to {name}")
    if image:
        for name in ("brave", "LICENSE", "resources.pak"):
            with (image / ORIGIN / name).open("rb") as installed, (browser / name).open("rb") as original:
                require(hashlib.file_digest(installed, "sha256").digest() ==
                        hashlib.file_digest(original, "sha256").digest(), f"Image mismatch for {name}")
        for level in ("managed", "recommended"):
            policy = Path("brave/policies") / level / "mertensia.json"
            require((image / "etc" / policy).read_bytes() == (ROOT / "system/config" / policy).read_bytes(),
                    f"Unexpected {level} policy")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="brave/ transaction directory")
    parser.add_argument("--image", type=Path, help="also compare an unpacked image root")
    parser.add_argument("--export", type=Path, help="new directory for notices and launcher pairs")
    parser.add_argument("--online", action="store_true", help="also verify upstream source references")
    args = parser.parse_args()
    inputs = json.loads((ROOT / "build-inputs/lock.json").read_bytes())["inputs"]
    paths = packages(inputs, args.directory)
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        extract(paths["brave-origin"], directory, [f"{ORIGIN}/{name}" for name in ("brave", "LICENSE", "resources.pak")]
                + ["usr/share/applications/" + name for name in DESKTOP])
        output = inspect(directory, args.image)
        if args.online:
            extract(paths["brave-keyring"], directory, ["usr/libexec/brave-key-updater", "usr/lib/sysctl.d/53-brave.conf"])
            source = runpy.run_path(str(ROOT / "scripts/check-brave-sources.py"))
            source["verify"](CORE, CHROMIUM, PACKAGES, directory, output)
            print("Upstream release, revision and selected source checks passed.")
        if args.export:
            args.export.mkdir()
            for name, data in output.items():
                (args.export / name).write_bytes(data)
    print(f"Signed Brave RPMs and notices verified. Credits SHA-256 {CREDITS}")
    print("See docs/brave.md for source links, obligations and unresolved permissions.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Brave verification incomplete: {error}") from error
