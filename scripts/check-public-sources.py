#!/usr/bin/env python3
"""Verify the public source mirror without staging another full source tree."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
from urllib.parse import quote, urlsplit
from urllib.request import urlopen

ASSEMBLY = runpy.run_path(str(Path(__file__).with_name("assemble-sources.py")))
BUILD = runpy.run_path(str(Path(__file__).with_name("build-inputs.py")))


def download(base, directory, name, expected):
    if not re.fullmatch(r"[A-Za-z0-9_+.~^%-]+", name) or name in (".", ".."):
        raise ValueError(f"Invalid source filename {name}")
    path = directory / name
    with urlopen(base + "/" + quote(name), timeout=120) as response, path.open("xb") as stream:
        if not response.url.startswith("https://"):
            raise ValueError("Insecure source redirect")
        shutil.copyfileobj(response, stream)
    ASSEMBLY["verify"](path, expected)
    return path


def bundle_inventory(lock, version):
    # Keep paths distinct even when the same RPM occurs in several transactions.
    files = []
    for transaction, plan in lock["inputs"]["transactions"].items():
        for package in plan["packages"]:
            path = f"/rpms/{transaction}/{package['file']}"
            files.append({"type": "file", "name": path, "bom-ref": path,
                          "hashes": [{"alg": "SHA-256", "content": package["sha256"]}],
                          "properties": [{"name": "mertensia:rpm", "value": package["rpm"]}]})
    if not files:
        raise ValueError("Empty bundle inventory")
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "metadata": {"component": {"type": "container", "name": "mertensiaos-integration",
                                       "version": version}}, "components": files}


def check(args):
    origin = urlsplit(args.base)
    if origin.scheme != "https" or not origin.hostname or origin.username is not None or origin.query or origin.fragment:
        raise ValueError("Supply a public HTTPS source directory without credentials or query")
    if not re.fullmatch("[0-9a-f]{64}", args.sha256):
        raise ValueError("Supply the reviewed SHA-256 of the public source index")
    lock = BUILD["read_lock"]()
    evidence = json.loads((args.directory / "sources.json").read_bytes())
    if evidence["lock_id"] != BUILD["input_id"](lock) or lock["inputs"]["recipe"] != BUILD["recipe"]():
        raise ValueError("Source inventory does not match the current lock")
    records = evidence["sources"]
    scope = "rpm-bundle" if args.retention else "images"
    if (evidence["schema"] != 1 or evidence["scope"] != scope or
            evidence["status"] != "requires-source-assembly" or not evidence["commit"] or
            (lock["bundle"] == "local") != args.retention):
        raise ValueError("Wrong source inventory for publication stage")
    ASSEMBLY["verify"](args.directory / "project.tar.gz", evidence["project_sha256"])
    ASSEMBLY["verify"](args.directory / "lock.json", evidence["lock_sha256"])
    if args.retention:
        inventory = bundle_inventory(lock, evidence["version"])
        (args.directory / "retained-rpms.cdx.json").write_bytes(BUILD["canonical"](inventory))
    base = args.base.rstrip("/")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        index = download(base, root, "SHA256SUMS", args.sha256)
        sums = {}
        for line in index.read_text().splitlines():
            digest, name = line.split("  ", 1)
            if name in sums or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Invalid source index")
            sums[name] = digest
        key = root / "key"
        fedora = lock["inputs"]["fedora"]
        with key.open("wb") as stream:
            subprocess.run(["podman", "run", "--rm", "--pull=never", "--network=none", "--entrypoint",
                            "/usr/bin/cat", args.image, f"/usr/share/pki/rpm-gpg/RPM-GPG-KEY-fedora-{fedora}-x86_64"],
                           check=True, stdout=stream)
        db = root / "rpmdb"
        subprocess.run(["rpmkeys", "--dbpath", db, "--import", key], check=True)

        def verify_source(source):
            record = records[source]
            if record["kind"] == "local":
                return []
            names = ([source + ".json", source + ".tar.gz"] if record["kind"] == "vendor-review"
                     else [record["file"]])
            with tempfile.TemporaryDirectory(dir=root) as workdir:
                cache = Path(workdir)
                for name in names:
                    download(base, cache, name, sums[name])
                paths = ASSEMBLY["collect"]({source: record}, cache, [], db)
                if record["kind"] == "vendor-review":
                    shutil.copyfile(paths[0], args.directory / paths[0].name)
                if source.startswith("skopeo-") and ".mertensia" in source:
                    ASSEMBLY["skopeo_notices"](paths[0], args.directory / "SKOPEO-NOTICES.txt")
                return names

        with ThreadPoolExecutor(4) as pool:
            files = {name for group in pool.map(verify_source, records) for name in group}
        if not files or not (args.directory / "SKOPEO-NOTICES.txt").stat().st_size:
            raise ValueError("Missing public sources or notices")
        delivery = {"base": base, "index_sha256": args.sha256, "files": {name: sums[name] for name in sorted(files)}}
        (args.directory / "public-sources.json").write_bytes(BUILD["canonical"](delivery))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--retention", action="store_true")
    check(parser.parse_args())
