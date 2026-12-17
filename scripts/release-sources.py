#!/usr/bin/env python3
"""Capture release evidence from local images. No downloads or publication."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / "scripts/build-inputs.py"))
REBUILDS = {
    "accountsservice": ("mertensia2", "accountsservice-homed-enumeration.patch"),
    "gnome-control-center": (
        "mertensia2",
        "gnome-control-center-mertensia-accounts.patch",
    ),
    "skopeo": ("mertensia1", "skopeo-fulcio-build-signer.patch"),
}
PLASMA = "mertensia-plasma"
SRPM = re.compile(r"[A-Za-z0-9_+.-]+-[A-Za-z0-9_+.~^]+-[A-Za-z0-9_+.~^]+\.src\.rpm")


def inspect_image(ref, desktop, lock_id, commit):
    if not ref or ref.startswith("-"):
        raise ValueError("Expected a local Podman image")
    (info,) = json.loads(BUILD["output"]("podman", "image", "inspect", ref))
    labels = info["Config"]["Labels"]
    if labels.get("io.github.mertensiaos.desktop") != desktop:
        raise ValueError(f"{ref}: wrong desktop")
    if lock_id and labels.get("io.github.mertensiaos.input-lock") != lock_id:
        raise ValueError(f"{ref}: wrong input-lock label, expected {lock_id}")
    if commit and labels.get("org.opencontainers.image.revision") != commit:
        raise ValueError(f"{ref}: release requires Git revision {commit}")
    # Resolve the tag once. Never pull, and run only the RPM query in the image.
    query = BUILD["RPM_QUERY"].rstrip("\n") + "\t%{LICENSE}\t%{VENDOR}\n"
    rows = BUILD["output"](
        "podman",
        "run",
        "--pull=never",
        "--rm",
        "--network=none",
        "--read-only",
        "--entrypoint",
        "/usr/bin/rpm",
        info["Id"],
        "-qa",
        "--qf",
        query,
    )
    packages = []
    for line in rows.splitlines():
        if line.startswith("gpg-pubkey\t"):
            continue
        row, license_text, vendor = line.rsplit("\t", 2)
        packages.append({"rpm": row, "license": license_text, "vendor": vendor})
    return {
        "image": ref,
        "id": info["Id"],
        "digest": info["Digest"],
        "packages": sorted(packages, key=lambda p: p["rpm"]),
    }


def sources(inputs, desktop, images):
    expected = inputs[
        "plasma_inventory" if desktop == "plasma" else "payload_inventory"
    ]
    transactions = inputs["transactions"]
    packages = {}
    for role, image in images.items():
        rows = Counter(expected)
        if role == "installer":
            delta = BUILD["installer_manifest"](inputs, expected)["transactions"][
                "installer"
            ]
            rows.subtract(delta["removed"])
            rows.update(delta["added"])
        actual = Counter(p["rpm"] for p in image["packages"])
        if actual != rows:
            raise ValueError(
                f"{role} inventory differs from lock. Missing {list(rows - actual)[:4]}, "
                f"unexpected {list(actual - rows)[:4]}"
            )
        for package in image["packages"]:
            row = package["rpm"]
            if packages.setdefault(row, package) != package:
                raise ValueError(f"Conflicting RPM headers for {row}")

    rebuilds = {}
    for name, (suffix, patch) in REBUILDS.items():
        items = transactions[name + "-source"]["packages"]
        if len(items) != 1:
            raise ValueError(f"Expected one locked source RPM for {name}")
        item = items[0]
        base, epoch, version, release, _, source = item["rpm"].split("\t")
        if (
            base != name
            or source != "(none)"
            or item["file"] != f"{name}-{version}-{release}.src.rpm"
            or not SRPM.fullmatch(item["file"])
            or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
        ):
            raise ValueError(f"Invalid locked source for {name}")
        files = [f"scripts/build-{name}.sh", "system/patches/" + patch]
        if name == "gnome-control-center":
            files.extend(
                "system/gnome/cc-mertensia-accounts." + ext for ext in ("c", "h")
            )
        rebuilds[f"{name}-{version}-{release}.{suffix}.src.rpm"] = {
            "kind": "rebuild",
            "file": item["file"],
            "sha256": item["sha256"],
            "project": files,
            "evr": [epoch, version, release + "." + suffix],
        }

    result = {}
    for row, package in packages.items():
        name, epoch, version, release, arch, source = row.split("\t")
        if not SRPM.fullmatch(source):
            raise ValueError(f"Missing or invalid SOURCERPM for {row}")
        base = source.rsplit("-", 2)[0]
        if source in rebuilds:
            record = rebuilds[source]
            if record["evr"] != [epoch, version, release]:
                raise ValueError(f"Rebuild version mismatch for {row}")
        elif name == PLASMA:
            workspace = [
                r.split("\t")[2:4]
                for r in expected
                if r.startswith("plasma-workspace\t")
            ]
            if (
                desktop != "plasma"
                or len(workspace) != 1
                or arch != "noarch"
                or [version, release]
                != [workspace[0][0], workspace[0][1] + ".mertensia1"]
                or source != f"{name}-{version}-{release}.src.rpm"
            ):
                raise ValueError(
                    f"Plasma defaults do not match plasma-workspace: {row}"
                )
            record = {
                "kind": "local",
                "project": [
                    "scripts/build-plasma-defaults.sh",
                    "system/config/plasma/mertensia-plasma.spec",
                ],
            }
        elif name in ("brave-origin", "brave-keyring"):
            items = [p for p in transactions["brave"]["packages"] if p["rpm"] == row]
            if len(items) != 1 or not re.fullmatch("[a-f0-9]{64}", items[0]["sha256"]):
                raise ValueError(
                    f"Missing unique locked Brave binary checksum for {row}"
                )
            record = {"kind": "vendor-review", "binary_sha256": items[0]["sha256"]}
        elif (
            base in REBUILDS
            or ".mertensia" in source
            or package["vendor"] != "Fedora Project"
        ):
            raise ValueError(
                f"Unmapped rebuild or vendor for {row}. Review the lock and add a source rule"
            )
        else:
            record = {"kind": "fedora", "file": source}
        if result.setdefault(source, record) != record:
            raise ValueError(f"Conflicting provenance for {source}")
    if not rebuilds.keys() <= result.keys() or not any(
        r.startswith("kernel-core\t") for r in expected
    ):
        raise ValueError("Missing required kernel-core or rebuilt package sources")
    if desktop == "plasma" and not any(r["kind"] == "local" for r in result.values()):
        raise ValueError("Missing Plasma defaults")
    return result


def bundle_sources(inputs, records):
    # Refresh publishes build tools and dependencies too. The lock carries
    # each binary checksum and the complete RPM query, including SOURCERPM.
    for transaction in inputs["transactions"].values():
        for item in transaction["packages"]:
            if item["file"].endswith(".src.rpm"):
                if not any(
                    r.get("file") == item["file"] and r.get("sha256") == item["sha256"]
                    for r in records.values()
                ):
                    raise ValueError(f"Unmapped locked SRPM {item['file']}")
                continue
            name, _, _, _, _, source = item["rpm"].split("\t")
            if not SRPM.fullmatch(source):
                raise ValueError(f"Missing source for locked RPM {item['file']}")
            if name.startswith("brave-"):
                if records.get(source, {}).get("binary_sha256") != item["sha256"]:
                    raise ValueError(f"Unreviewed vendor input {item['file']}")
                continue
            records.setdefault(source, {"kind": "fedora", "file": source})


def bundle_inventory(lock, version):
    # Keep paths distinct even when the same RPM occurs in several transactions.
    files = []
    for transaction, plan in lock["inputs"]["transactions"].items():
        for package in plan["packages"]:
            path = f"/rpms/{transaction}/{package['file']}"
            files.append(
                {
                    "type": "file",
                    "name": path,
                    "bom-ref": path,
                    "hashes": [{"alg": "SHA-256", "content": package["sha256"]}],
                    "properties": [{"name": "mertensia:rpm", "value": package["rpm"]}],
                }
            )
    if not files:
        raise ValueError("Empty bundle inventory")
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "component": {
                "type": "container",
                "name": "mertensiaos-integration",
                "version": version,
            }
        },
        "components": files,
    }


def capture(args):
    lock = BUILD["read_lock"]()
    inputs = lock["inputs"]
    lock_id = BUILD["input_id"](lock)
    if not args.check_only and inputs["recipe"] != BUILD["recipe"]():
        raise ValueError("RPM recipe differs from lock. Refresh the build inputs")
    draft = lock["bundle"] == "local" and args.version == "lock-" + lock_id
    commit = None
    if not args.check_only:
        if lock["bundle"] == "local" and not draft:
            raise ValueError("Retain the RPM bundle before release or use --check-only")
        paths = ["--", ".", ":(exclude)build-inputs/lock.json"] if draft else []
        if BUILD["output"](
            "git", "status", "--porcelain", "--untracked-files=all", *paths
        ):
            raise ValueError(
                "Use a clean checkout of the release commit and an external output directory"
            )
        commit = BUILD["output"]("git", "rev-parse", "HEAD")
    expected_lock = "refresh" if draft else lock_id
    labels = (
        (None, None) if args.check_only else (expected_lock, None if draft else commit)
    )
    images = {"payload": inspect_image(args.image, args.desktop, *labels)}
    if args.installer_image:
        images["installer"] = inspect_image(args.installer_image, args.desktop, *labels)
    records = sources(inputs, args.desktop, images)
    if draft:
        bundle_sources(inputs, records)
    evidence = {
        "schema": 1,
        "version": args.version,
        "desktop": args.desktop,
        "images": images,
        "scope": "rpm-bundle" if draft else "images",
        "commit": commit,
        "lock_id": lock_id,
        "sources": records,
        "bundle": lock["bundle"],
        "status": "check-only" if args.check_only else "requires-source-assembly",
    }
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or any(out.iterdir()):
        raise ValueError(f"Use a fresh evidence directory: {out}")
    if commit:
        if draft:
            inventory = bundle_inventory(lock, args.version)
            (out / "retained-rpms.cdx.json").write_bytes(BUILD["canonical"](inventory))
        # A refresh precedes the commit that retains its new lock. Always
        # supply the actual build lock alongside the project tree.
        (out / "lock.json").write_bytes(BUILD["canonical"](lock))
        evidence["lock_sha256"] = BUILD["checksum"](out / "lock.json")
        archive = out / "project.tar.gz"
        BUILD["run"](
            "git",
            "archive",
            "--format=tar.gz",
            "--prefix=MertensiaOS/",
            "--output=" + str(archive.resolve()),
            commit,
        )
        evidence["project_sha256"] = BUILD["checksum"](archive)
    manifest = out / "sources.json"
    manifest.write_bytes(BUILD["canonical"](evidence))
    digest = BUILD["checksum"](manifest)
    (out / "sources.sha256").write_text(f"{digest}  sources.json\n")
    print(
        f"{len(records)} source records, {evidence['status']}. sources.json SHA-256 {digest}"
    )
    for source, record in records.items():
        if record["kind"] == "vendor-review":
            print(
                f"Vendor source and redistribution review required: {source}",
                file=sys.stderr,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", required=True, choices=("gnome", "plasma"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--installer-image")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="development inventory only, cannot assemble",
    )
    args = parser.parse_args()
    if not re.fullmatch(
        r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", args.version
    ) or args.version in {"latest", "testing", "plasma-latest", "plasma-testing"}:
        parser.error("Supply an immutable release version")
    try:
        capture(args)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Source evidence failed: {error}")


if __name__ == "__main__":
    main()
