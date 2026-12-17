#!/usr/bin/env python3
"""Assemble a verified, static source directory from authenticated release evidence."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import quote
from urllib.request import urlopen


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path, expected):
    if path.is_symlink() or not path.is_file() or checksum(path) != expected:
        raise ValueError(
            f"Missing or incorrect SHA-256 for {path}, expected {expected}"
        )


def verify_rpm(path, db, expected):
    if expected:
        verify(path, expected)
    subprocess.run(
        [
            "rpmkeys",
            "--dbpath",
            db,
            "--define",
            "_pkgverify_level signature",
            "--checksig",
            path,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    header = subprocess.check_output(
        [
            "rpm",
            "-qp",
            "--qf",
            "%{NAME}-%{VERSION}-%{RELEASE}.src.rpm %{SOURCEPACKAGE}",
            path,
        ],
        text=True,
    )
    if header != path.name + " 1":
        raise ValueError(f"Wrong source RPM header for {path}: {header}")


def acquire(cache, filename, mirrors, db, expected):
    path = cache / filename
    if path.is_symlink():
        raise ValueError(f"Refusing symlink {path}")
    if path.exists():
        verify_rpm(path, db, expected)
        return path
    name, version, release = filename.removesuffix(".src.rpm").rsplit("-", 2)
    errors = []
    with tempfile.TemporaryDirectory(dir=cache) as work:
        temp = Path(work) / filename
        for mirror in mirrors:
            url = mirror.format(
                file=quote(filename),
                name=quote(name),
                initial=quote(name[0].lower()),
                version=quote(version),
                release=quote(release),
            )
            if not url.startswith("https://"):
                raise ValueError("Use an HTTPS source mirror")
            try:
                with urlopen(url, timeout=120) as response, temp.open("wb") as stream:
                    if not response.url.startswith("https://"):
                        raise ValueError("Insecure redirect")
                    shutil.copyfileobj(response, stream)
                verify_rpm(temp, db, expected)
                temp.replace(path)
                return path
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                errors.append(f"{url}: {error}")
    raise ValueError(
        f"Missing verified {path}. Supply that exact signed SRPM. " + " ".join(errors)
    )


def vendor_files(cache, source, record):
    review = cache / (source + ".json")
    archive = cache / (source + ".tar.gz")
    if not review.is_file() or review.is_symlink():
        raise ValueError(f"Vendor review required: {review} and {archive}")
    data = json.loads(review.read_bytes())
    if (
        data["binary_sha256"] != record["binary_sha256"]
        or data["source_rpm"] != source
        or data["approved"] is not True
        or not data["public_notice"].strip()
    ):
        raise ValueError(
            f"Missing approval, public notice or exact binary match in {review}"
        )
    verify(archive, data["archive_sha256"])
    with tarfile.open(archive, "r:gz") as contents:
        if not any(entry.isfile() and entry.size for entry in contents):
            raise ValueError(f"No files in {archive}")
    return [review, archive]


def skopeo_notices(path, output):
    # Read only the upstream source tarball from the verified SRPM. Preserve
    # vendored NOTICE texts even when Fedora's binary ships only LICENSE.
    with tempfile.TemporaryFile() as payload, tempfile.TemporaryFile() as archive:
        subprocess.run(["rpm2cpio", path], check=True, stdout=payload)
        payload.seek(0)
        subprocess.run(
            ["cpio", "-i", "--quiet", "--to-stdout", "*.tar.gz"],
            stdin=payload,
            stdout=archive,
            check=True,
        )
        archive.seek(0)
        with (
            tarfile.open(fileobj=archive, mode="r:gz") as contents,
            output.open("wb") as notices,
        ):
            for entry in contents:
                if entry.isfile() and Path(entry.name).name.upper() in (
                    "NOTICE",
                    "NOTICE.TXT",
                ):
                    notices.write(f"\n--- {entry.name} ---\n".encode())
                    shutil.copyfileobj(contents.extractfile(entry), notices)
            if not notices.tell():
                raise ValueError(f"Review changed Skopeo notice layout in {path}")


def collect(records, cache, mirrors, db):
    paths = []
    errors = []
    for source, record in records.items():
        try:
            if Path(source).name != source or not source.endswith(".src.rpm"):
                raise ValueError(f"Invalid source name {source}")
            kind = record["kind"]
            if kind == "vendor-review":
                paths.extend(vendor_files(cache, source, record))
            elif kind in ("fedora", "rebuild"):
                filename = record["file"]
                if Path(filename).name != filename or not filename.endswith(".src.rpm"):
                    raise ValueError(f"Invalid SRPM filename {filename}")
                expected = record["sha256"] if kind == "rebuild" else None
                paths.append(acquire(cache, filename, mirrors, db, expected))
            elif kind != "local":
                raise ValueError(f"Unknown source type {kind}")
        except (
            OSError,
            ValueError,
            KeyError,
            subprocess.CalledProcessError,
            tarfile.TarError,
        ) as error:
            errors.append(f"{source}: {error}")
    if errors:
        raise ValueError("\n".join(errors))
    return paths


def assemble(args):
    manifest = args.evidence / "sources.json"
    verify(manifest, args.sha256)
    data = json.loads(manifest.read_bytes())
    if (
        data["schema"] != 1
        or data["status"] != "requires-source-assembly"
        or not data["commit"]
    ):
        raise ValueError("Expected release evidence from a clean checkout")
    project = args.evidence / "project.tar.gz"
    verify(project, data["project_sha256"])
    lock = args.evidence / "lock.json"
    verify(lock, data["lock_sha256"])
    if args.output.exists():
        raise ValueError(f"Will not overwrite {args.output}")
    args.cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as db:
        for key in args.fedora_key:
            subprocess.run(
                ["rpmkeys", "--dbpath", db, "--import", key.resolve()], check=True
            )
        paths = collect(data["sources"], args.cache, args.mirror, db)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as work:
        stage = Path(work) / "sources"
        stage.mkdir()
        for path in [manifest, project, lock, *paths]:
            shutil.copyfile(path, stage / path.name)
        (skopeo,) = [
            r["file"]
            for r in data["sources"].values()
            if r["kind"] == "rebuild" and r["file"].startswith("skopeo-")
        ]
        skopeo_notices(stage / skopeo, stage / "SKOPEO-NOTICES.txt")
        sums = stage / "SHA256SUMS"
        lines = [f"{checksum(path)}  {path.name}\n" for path in sorted(stage.iterdir())]
        sums.write_text("".join(lines))
        stage.rename(args.output)
    print(
        f"{data['desktop']} {data['version']} SHA256SUMS SHA-256 {checksum(args.output / 'SHA256SUMS')}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument(
        "--sha256", required=True, help="authenticated sources.json SHA-256"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--fedora-key", type=Path, action="append", required=True)
    parser.add_argument(
        "--mirror",
        action="append",
        default=[],
        help="HTTPS URL template, repeat for fallback",
    )
    try:
        assemble(parser.parse_args())
    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
        tarfile.TarError,
    ) as error:
        sys.exit(f"Source assembly failed: {error}")


if __name__ == "__main__":
    main()
