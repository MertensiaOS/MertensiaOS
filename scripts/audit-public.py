#!/usr/bin/env python3
"""Anonymous GET-only inventory. Never pull or execute an untrusted image."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile
from urllib.parse import urljoin

import requests

API = "https://api.github.com/repos/MertensiaOS/MertensiaOS"
REGISTRY = "https://ghcr.io"
CHANNELS = {"latest", "testing", "plasma-latest", "plasma-testing"}
ACCEPT = "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"


def anonymous(url, **options):
    with requests.Session() as session:
        session.trust_env = False  # Never use a developer's .netrc.
        return session.get(url, **options)


def get(url, headers=None):
    response = anonymous(url, headers=headers, timeout=30, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"{url}: HTTP {response.status_code}")
    return response


def pages(url, headers=None):
    prefix = url.split("?")[0] + "?"
    if url.startswith(API + "/"):
        prefix = "https://api.github.com/"
    seen = set()
    while url:
        if url in seen or not url.startswith(prefix):
            raise ValueError("Unexpected pagination link")
        seen.add(url)
        response = get(url, headers)
        yield response.json()
        link = response.links.get("next")
        url = urljoin(url, link["url"]) if link else None


@contextmanager
def blob(base, headers, descriptor):
    digest = descriptor["digest"]
    if not re.fullmatch("sha256:[0-9a-f]{64}", digest) or descriptor["size"] > 1024**3:
        raise ValueError("Invalid or oversized blob")
    with (
        anonymous(
            base + "/blobs/" + digest, headers=headers, timeout=90, stream=True
        ) as response,
        tempfile.TemporaryFile() as data,
    ):
        response.raise_for_status()
        checksum = hashlib.sha256()
        for chunk in response.iter_content(1024**2):
            data.write(chunk)
            checksum.update(chunk)
            if data.tell() > descriptor["size"]:
                raise ValueError("Blob size mismatch")
        if (
            data.tell() != descriptor["size"]
            or digest != "sha256:" + checksum.hexdigest()
        ):
            raise ValueError("Blob digest mismatch")
        data.seek(0)
        yield data


def scan(base, headers, manifest, bundle):
    layers = manifest["layers"]
    if not bundle:
        with blob(base, headers, manifest["config"]) as data:
            history = [
                entry
                for entry in json.load(data)["history"]
                if not entry.get("empty_layer")
            ]
        layers = [
            layer
            for entry, layer in zip(history, layers, strict=True)
            if {"rpm/fedora-logos", "rpm/openh264"}.intersection(
                entry.get("comment", "").split()
            )
        ]
    found = {}
    for layer in layers:
        with (
            blob(base, headers, layer) as data,
            tarfile.open(fileobj=data, mode="r|*") as archive,
        ):
            paths = [
                item.name
                for item in archive
                if item.isfile()
                and re.search(
                    r"(^|/)(fedora-logos/fedora_logo\.svg|libopenh264\.so[.0-9]*|"
                    r"(fedora-logos|openh264|plasma-lookandfeel-fedora)-[^/]+\.rpm)$",
                    item.name,
                )
            ]
        if paths:
            found[layer["digest"]] = paths
    return found


def inspect(base, headers, tag, observations, scan_tags):
    result = {}
    try:
        response = get(base + "/manifests/" + tag, headers)
        digest = "sha256:" + hashlib.sha256(response.content).hexdigest()
        if digest != response.headers["Docker-Content-Digest"]:
            raise ValueError("Registry digest mismatch")
        layers = [item["digest"] for item in response.json()["layers"]]
        matches = {
            layer: observations[layer] for layer in layers if layer in observations
        }
        result = {"digest": digest, "observed_paths": matches}
        fresh = (
            scan(base, headers, response.json(), tag.startswith("lock-"))
            if tag in scan_tags
            else {}
        )
        return {
            "digest": digest,
            "observed_paths": matches,
            "scanned_now": fresh,
            "status": "matched" if matches or fresh else "inconclusive",
        }
    except (
        requests.RequestException,
        ValueError,
        KeyError,
        TypeError,
        tarfile.TarError,
    ) as error:
        return {**result, "error": str(error)}


def inventory(repo, observations, scan_tags):
    name = "mertensiaos/" + repo
    token = get(
        f"{REGISTRY}/token?service=ghcr.io&scope=repository:{name}:pull"
    ).json()["token"]
    headers = {"Authorization": "Bearer " + token, "Accept": ACCEPT}
    base = f"{REGISTRY}/v2/{name}"
    tags = {
        tag
        for page in pages(base + "/tags/list?n=100", headers)
        for tag in page["tags"]
    }
    signatures = sorted(
        tag for tag in tags if re.fullmatch(r"sha256-[0-9a-f]{64}\.sig", tag)
    )
    targets = tags.difference(signatures)
    if repo == "mertensiaos":
        targets.update(CHANNELS)
    with ThreadPoolExecutor(5) as pool:
        results = pool.map(
            lambda tag: inspect(base, headers, tag, observations, scan_tags),
            sorted(targets),
        )
        return {
            "signature_tags": signatures,
            "manifests": dict(zip(sorted(targets), results)),
        }


def github():
    releases = [
        {"tag": item["tag_name"], "assets": [a["name"] for a in item["assets"]]}
        for page in pages(API + "/releases?per_page=100")
        for item in page
    ]
    artifacts = [
        {"name": item["name"], "expired": item["expired"], "id": item["id"]}
        for page in pages(API + "/actions/artifacts?per_page=100")
        for item in page["artifacts"]
    ]
    for item in artifacts:
        if item["name"].startswith("mertensiaos-") and not item["expired"]:
            with anonymous(
                f"{API}/actions/artifacts/{item['id']}/zip",
                timeout=30,
                allow_redirects=False,
                stream=True,
            ) as response:
                item["anonymous_archive_http"] = response.status_code
    return {"releases": releases, "actions_metadata_only": artifacts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "observations",
        nargs="*",
        type=Path,
        help="previous layer scan logs (sha256:DIGEST path [size])",
    )
    observations = {}
    parser.add_argument(
        "--scan-tag",
        action="append",
        default=[],
        help="inspect selected Chunkah package layers",
    )
    args = parser.parse_args()
    for log in args.observations:
        for line in log.read_text().splitlines():
            digest, path, *_ = line.split()
            if not re.fullmatch("sha256:[0-9a-f]{64}", digest):
                raise ValueError(f"Invalid layer digest in {log}")
            observations.setdefault(digest, []).append(path)
    report = {}
    failed = False
    for repo in ("github", "mertensiaos", "mertensiaos-integration"):
        try:
            result = (
                github()
                if repo == "github"
                else inventory(repo, observations, args.scan_tag)
            )
            report[repo] = result
            failed |= any(
                "error" in entry for entry in result.get("manifests", {}).values()
            )
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            tarfile.TarError,
        ) as error:
            report[repo] = {"error": str(error)}
            failed = True
    missing = set(args.scan_tag) - {
        tag for repo in report.values() for tag in repo.get("manifests", {})
    }
    if missing:
        report["missing_scan_tags"] = sorted(missing)
        failed = True
    print(json.dumps(report, indent=2))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
