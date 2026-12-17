#!/usr/bin/python3
"""Prepare Image Builder's ISO manifest for packaging the live system."""

import hashlib
import json
import os
import re
from pathlib import Path
import sys
import tempfile


def exclude_live_initramfs(stages):
    """Only omit the copy that the bootloader already reads outside SquashFS."""
    copied = []
    for stage in stages:
        if stage["type"] == "org.osbuild.copy":
            for path in stage["options"]["paths"]:
                if path["to"] == "tree:///images/pxeboot/initrd.img":
                    copied.append(path["from"])
        if stage["type"] != "org.osbuild.squashfs":
            continue
        if len(copied) != 1 or not re.fullmatch(
            r"input://tree/lib/modules/[^/]+/initramfs[.]img", copied[0]
        ):
            raise SystemExit("Expected a live initramfs copy before building SquashFS")
        # mksquashfs applies regexes per path component, relative to the
        # live root. Never match the offline store under var/lib/containers.
        kernel = copied[0].split("/")[-2]
        stage["options"]["exclude_paths"].append(
            f"usr/lib/modules/^{re.escape(kernel)}$/^initramfs[.]img$"
        )
        return
    raise SystemExit("Expected a live SquashFS stage")


def prepare_manifest(manifest, epoch, metadata_recipe):
    if manifest.get("version") != "2":
        raise SystemExit("Expected an osbuild v2 ISO manifest")
    for pipeline in manifest["pipelines"]:
        pipeline["source-epoch"] = epoch

    live_pipelines = [
        pipeline for pipeline in manifest["pipelines"] if pipeline["name"] == "os-tree"
    ]
    if len(live_pipelines) != 1:
        raise SystemExit(
            "Expected one live root filesystem pipeline in the ISO manifest"
        )
    live_stages = live_pipelines[0]["stages"]
    payload_stages = [
        stage for stage in live_stages if stage["type"] == "org.osbuild.skopeo"
    ]
    if len(payload_stages) != 1:
        raise SystemExit("Expected one offline payload copy stage in the ISO manifest")
    options = payload_stages[0]["options"]
    if options["destination"] != {"type": "containers-storage"}:
        raise SystemExit("Unexpected destination for the ISO payload copy stage")
    # Keep the unpacked overlay layers so SquashFS can deduplicate their
    # files against the live root. Normalize the store before SELinux labeling.
    live_stages.append(
        {
            "type": "org.mertensia.iso-metadata",
            "options": {"recipe": metadata_recipe, "store": True},
        }
    )
    # Image Builder labels its build environment. The separate root that gets
    # compressed into the live SquashFS also needs the installer's file labels.
    live_stages.append(
        {
            "type": "org.osbuild.selinux",
            "options": {
                "file_contexts": "etc/selinux/targeted/contexts/files/file_contexts",
                "exclude_paths": ["/sysroot"],
            },
        }
    )

    efi_pipelines = [
        pipeline
        for pipeline in manifest["pipelines"]
        if any(stage["type"] == "org.osbuild.mkfs.fat" for stage in pipeline["stages"])
        and any(stage["type"] == "org.osbuild.discinfo" for stage in pipeline["stages"])
    ]
    if len(efi_pipelines) != 1:
        raise SystemExit(
            "Expected one EFI image and disc metadata pipeline in the ISO manifest"
        )
    exclude_live_initramfs(efi_pipelines[0]["stages"])
    efi_pipelines[0]["stages"].append(
        {
            "type": "org.mertensia.iso-metadata",
            "options": {"recipe": metadata_recipe},
        }
    )


def main():
    osbuild = "/usr/bin/osbuild"
    args = [osbuild, *sys.argv[1:]]
    if "-" not in args[1:]:
        os.execv(osbuild, args)

    manifest = json.load(sys.stdin)
    with Path("/usr/lib/osbuild/stages/org.mertensia.iso-metadata").open(
        "rb"
    ) as stream:
        recipe = hashlib.file_digest(stream, "sha256").hexdigest()
    prepare_manifest(manifest, int(os.environ["MERTENSIA_OSBUILD_EPOCH"]), recipe)
    data = (json.dumps(manifest, indent=2) + "\n").encode()
    Path(os.environ["MERTENSIA_OSBUILD_MANIFEST"]).write_bytes(data)
    with tempfile.TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        os.dup2(stream.fileno(), sys.stdin.fileno())
        os.execv(osbuild, args)


if __name__ == "__main__":
    main()
