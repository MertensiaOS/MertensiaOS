#!/usr/bin/env python3
"""Check local Podman layers before embedding or publishing them."""

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys

check_packages = runpy.run_path(str(Path(__file__).with_name("locked-rpms.py")))[
    "check_packages"
]
REQUIRED = {"generic-release", "generic-release-common", "generic-logos", "noopenh264"}
RESTRICTED = re.compile(
    r"(^|/)(fedora-(?:remix-)?logos(?:-[^/]+\.rpm)?|fedora-release[^/]*\.rpm|org\.fedoraproject\.fedora\w*\.desktop|"
    r"openh264(?:-[^/]+\.rpm)?|libopenh264\.so[^/]*|fedora[-_](?:logo|gdm|whitelogo)[^/]*|"
    r"fedora\.(?:icns|vol)|fedora-media\.vol|start-here-kde-fedora\.png|"
    r"org\.fedoraproject\.Fedora-[^/]+\.swidtag)(?:/|$)"
)


def output(*command):
    return subprocess.check_output(command, text=True).strip()


def layers(image):
    # Inspect the underlying diffs, including files masked by later whiteouts.
    [info] = json.loads(output("podman", "image", "inspect", image))
    driver = info["GraphDriver"]
    if driver["Name"] != "overlay":
        raise ValueError(
            "Distribution layer audit requires rootful Podman overlay storage"
        )
    data = driver["Data"]
    roots = [data["UpperDir"], *data.get("LowerDir", "").split(":")]
    roots = [Path(root) for root in roots if root]
    if len(roots) != len(info["RootFS"]["Layers"]):
        raise ValueError("Incomplete Podman layer list")
    return roots


def files(root):
    def fail(error):
        raise error

    for directory, subdirs, names in os.walk(root, onerror=fail):
        for name in subdirs:
            path = Path(directory) / name
            if path.is_symlink():
                yield path
        for name in names:
            yield Path(directory) / name


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def audit_bundle(image, transactions):
    expected = {
        f"rpms/{name}/{item['file']}": item["sha256"]
        for name, transaction in transactions.items()
        for item in transaction["packages"]
    }
    for root in layers(image):
        for path in files(root):
            key = path.relative_to(root).as_posix()
            if (
                path.is_symlink()
                or key not in expected
                or checksum(path) != expected.pop(key)
            ):
                raise ValueError(f"Unexpected or modified bundle layer file: {key}")
    if expected:
        raise ValueError(f"Missing bundle file: {next(iter(expected))}")


def audit_layer(root, allowed):
    for path in files(root):
        relative = path.relative_to(root).as_posix()
        if relative.startswith("sysroot/ostree/repo/objects/"):
            raise ValueError(f"Embedded upstream OSTree object: {path}")
        if (
            path.name == "os-release"
            and not path.is_symlink()
            and relative in ("usr/lib/os-release", "etc/os-release")
        ):
            if "ID=mertensiaos" not in path.read_text().splitlines():
                raise ValueError(f"Unexpected OS identity in {path}")
        if path.name == "BOOTX64.CSV" and not path.is_symlink():
            if not path.read_text(encoding="utf-16").startswith(
                "shimx64.efi,MertensiaOS,"
            ):
                raise ValueError(f"Unexpected boot entry in {path}")
        if not RESTRICTED.search(relative):
            continue
        key = "/" + relative
        if (
            key not in allowed
            or (os.readlink(path) if path.is_symlink() else checksum(path))
            != allowed[key]
        ):
            raise ValueError(f"Unexpected distribution asset in {root}: {key}")


def audit_image(image):
    command = [
        "podman",
        "run",
        "--pull=never",
        "--rm",
        "--network=none",
        "--entrypoint",
        "/usr/bin/rpm",
        image,
    ]
    rows = output(*command, "-qa", "--qf", "%{NAME}\\t%{SOURCERPM}\\n").splitlines()
    check_packages(rows)
    missing = REQUIRED - {row.split("\t")[0] for row in rows}
    if missing:
        raise ValueError(f"Missing distribution packages: {sorted(missing)}")
    # Chunkah normalizes modification times when repacking the payload.
    subprocess.run(
        [*command, "-V", "--nomtime", "generic-logos", "noopenh264"], check=True
    )
    provider = output(
        *command, "-q", "--whatprovides", "libopenh264.so.8()(64bit)", "--qf", "%{NAME}"
    )
    if provider != "noopenh264":
        raise ValueError(f"Unexpected OpenH264 ABI provider: {provider}")
    # generic-logos intentionally owns some fedora-* compatibility filenames.
    allowed = {}
    for line in output(
        *command, "-q", "--dump", "generic-logos", "noopenh264"
    ).splitlines():
        fields = line.split()
        allowed[fields[0]] = fields[3] if fields[-1] == "X" else fields[-1]
    for root in layers(image):
        audit_layer(root, allowed)


if __name__ == "__main__":
    if not sys.argv[1:]:
        sys.exit("Supply a local payload or installer image")
    for reference in dict.fromkeys(sys.argv[1:]):
        audit_image(reference)
