#!/usr/bin/env python3
"""Resolve, retain and consume MertensiaOS build inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "build-inputs/config.json"
LOCK = ROOT / "build-inputs/lock.json"
REPOSITORY = "ghcr.io/mertensiaos/mertensiaos-integration"
TRANSACTIONS = {
    *(f"{name}-{step}" for name in ("accountsservice", "gnome-control-center", "skopeo")
      for step in ("tools", "source", "builddep")),
    "fedora-update", "payload-core", "payload-desktop", "payload-skopeo", "payload-apps", "gnome", "brave", "installer",
}
RECIPE = ("Containerfile", "Containerfile.gnome", "Containerfile.plasma", "Containerfile.installer", "scripts/locked-rpms.py",
          "scripts/build-accountsservice.sh", "scripts/build-gnome-control-center.sh", "scripts/build-skopeo.sh")
RPM_QUERY = "%{NAME}\t%{EPOCHNUM}\t%{VERSION}\t%{RELEASE}\t%{ARCH}\t%{SOURCERPM}\n"
BUILD_EPOCH = "946684800"  # 2000-01-01 UTC, representable by ISO boot filesystems.


def canonical(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def recipe():
    return {name: checksum(ROOT / name) for name in RECIPE}


def input_id(lock):
    return digest(canonical(lock["inputs"]))


def read_lock(path=LOCK):
    lock = json.loads(path.read_bytes())
    expected = TRANSACTIONS | {"plasma"} if "plasma_inventory" in lock["inputs"] else TRANSACTIONS
    if lock["schema"] != 1 or set(lock["inputs"]["transactions"]) != expected:
        raise ValueError("Incomplete or unsupported build-input lock")
    if not re.fullmatch(re.escape(REPOSITORY) + r"@sha256:[a-f0-9]{64}", lock["bundle"]):
        raise ValueError("Build-input bundle must use an immutable digest in the official repository")
    inputs = lock["inputs"]
    if not re.fullmatch(r"quay\.io/fedora/fedora-bootc@sha256:[a-f0-9]{64}", inputs["base"]):
        raise ValueError("Invalid Fedora bootc pin")
    return lock


def verify_snapshot(lock, directory):
    for name, transaction in lock["inputs"]["transactions"].items():
        for item in transaction["packages"]:
            filename = item["file"]
            if not re.fullmatch(r"[a-zA-Z0-9_+.~^%-]+\.rpm", filename):
                raise ValueError(f"Invalid locked RPM filename: {filename}")
            rpm = directory / name / filename
            if rpm.is_symlink() or checksum(rpm) != item["sha256"]:
                raise ValueError(f"Locked RPM checksum mismatch: {rpm}")


def acquire(lock, directory):
    image = lock["bundle"]
    cached = subprocess.run(("podman", "image", "exists", image), cwd=ROOT)
    if cached.returncode == 1:
        run("podman", "pull", image)
    else:
        cached.check_returncode()
    container = output("podman", "create", "--entrypoint", "/unused", image)
    try:
        run("podman", "cp", f"{container}:/rpms/.", str(directory))
    finally:
        run("podman", "rm", container)


def get_inventory(image):
    rows = output("podman", "run", "--rm", "--network=none", "--entrypoint", "/usr/bin/rpm",
                  image, "-qa", "--qf", RPM_QUERY)
    return sorted(row for row in rows.splitlines() if not row.startswith("gpg-pubkey\t"))


def pull_base(reference):
    manifest = reference.rsplit("@", 1)[1]
    mirror = f"registry.fedoraproject.org/fedora-bootc@{manifest}"
    sources = (reference, mirror)
    for source in sources:
        result = subprocess.run(("podman", "image", "exists", source), cwd=ROOT)
        if result.returncode == 0:
            return source
        if result.returncode != 1:
            result.check_returncode()
    for source in sources:
        result = subprocess.run(("podman", "pull", source),
                                cwd=ROOT, text=True, stderr=subprocess.PIPE)
        if result.returncode == 0:
            return source
        print(result.stderr.rstrip(), file=sys.stderr)
    raise ValueError(f"Unable to pull locked Fedora bootc manifest {manifest} from Quay or Fedora")


def build(kind, image, parent, snapshot, lock, *, refresh=False, args=()):
    release = input_id(lock) if not refresh else "refresh"
    podman = ["podman"]
    options = ["--security-opt", "label=disable", "--build-arg", f"INPUT_LOCK_REVISION={release}"]
    if refresh:
        options += ["--no-cache", "--build-arg", "RPM_INPUT_MODE=refresh"]
    else:
        # OverlayFS defaults vary with the host kernel. Redirects and metadata
        # copy-up can switch the diff algorithm and change the resulting layer.
        driver = output("podman", "info", "--format", "{{.Store.GraphDriverName}}")
        if driver == "overlay":
            podman += ["--storage-opt", "overlay.mountopt=nodev,redirect_dir=off,metacopy=off"]
        options += ["--network=none", f"--timestamp={BUILD_EPOCH}",
                    "--http-proxy=false", "--build-arg", f"SOURCE_DATE_EPOCH={BUILD_EPOCH}"]
    mode = "rw" if refresh else "ro"
    # Mount directly at Fedora's /mnt symlink target. Older crun cannot mount
    # through the dangling symlink, and Buildah can leave mount points in /run.
    options += ["--volume", f"{snapshot.resolve()}:/var/mnt:{mode}"]
    if kind == "common":
        base = pull_base(lock["inputs"]["base"])
        options += ["--build-arg", f"FEDORA_BASE={base}"]
        containerfile = "Containerfile"
    else:
        options += ["--build-arg", f"BASE_IMAGE={parent}"]
        containerfile = "Containerfile." + kind
    run(*podman, "build", *options, *args, "-f", containerfile, "-t", image, ".")


def installer_manifest(inputs, parent_inventory):
    # Shared dependencies (e.g. kde-filesystem) are already installed in
    # Plasma. Omit only exact inventory matches from the expected RPM delta.
    transaction = inputs["transactions"]["installer"]
    shared = set(transaction["added"]).intersection(parent_inventory)
    adjusted = transaction | {
        "added": [row for row in transaction["added"] if row not in shared],
        "packages": [rpm for rpm in transaction["packages"] if rpm["rpm"] not in shared],
    }
    return inputs | {"transactions": inputs["transactions"] | {"installer": adjusted}}


def normal_build(args):
    lock = read_lock()
    config = json.loads(CONFIG.read_text())
    if any(lock["inputs"][name] != config[name] for name in config):
        raise ValueError("Configure tool/Fedora updates through the lock refresh")
    has_plasma = "plasma_inventory" in lock["inputs"]
    if lock["inputs"]["recipe"] != recipe():
        raise ValueError("RPM build recipe changed; refresh build-inputs/lock.json")
    options = ["--jobs", args.jobs, "--pull=missing"]
    if args.no_cache:
        options.append("--no-cache")
    if args.kind == "plasma" and not has_plasma and args.mode != "development":
        raise ValueError("Refresh the input lock before releasing Plasma")
    if args.kind == "installer":
        source = args.source or args.parent
        if args.mode == "production":
            for image in dict.fromkeys((args.parent, source)):
                observed = output("podman", "image", "inspect", "--format",
                                  '{{index .Config.Labels "org.mertensiaos.input-lock"}}', image)
                if observed != input_id(lock):
                    raise ValueError("Production payload and installer must use the same build-input lock")
        size = output("podman", "image", "inspect", "--format", "{{.Size}}", source)
        if not size.isdecimal() or int(size) <= 0:
            raise ValueError("Could not determine the installer payload size")
        options += ["--build-arg", f"SOURCE_IMAGE={source}", "--build-arg", f"SOURCE_IMAGE_SIZE={size}",
                    "--build-arg", f"TARGET_IMAGE={args.target or args.parent}", "--build-arg", f"BUILD_MODE={args.mode}"]
    with tempfile.TemporaryDirectory(prefix="mertensia-rpms-") as work:
        directory = Path(work) / "rpms"
        if args.snapshot:
            shutil.copytree(args.snapshot, directory)
        else:
            directory.mkdir()
            acquire(lock, directory)
        # The existing retained bundle predates the GNOME transaction.
        # Repartition its signed files before verifying every checksum.
        if not (directory / "gnome").exists():
            (directory / "gnome").mkdir()
            moved = {item["file"] for item in lock["inputs"]["transactions"]["gnome"]["packages"]}
            for old in ("payload-desktop", "payload-apps"):
                for path in (directory / old).glob("*.rpm"):
                    if path.name in moved:
                        path.rename(directory / "gnome" / path.name)
        verify_snapshot(lock, directory)
        manifest = lock["inputs"]
        if args.kind == "installer":
            parent = get_inventory(args.parent)
            if "plasma-desktop" in {row.split("\t", 1)[0] for row in parent}:
                if args.mode == "production" and parent != manifest.get("plasma_inventory"):
                    raise ValueError("Plasma installer requires the locked Plasma inventory")
                manifest = installer_manifest(manifest, parent)
        (directory / "manifest.json").write_bytes(canonical(manifest))
        if args.kind == "installer" and args.boot_layout == "sealed-composefs":
            (directory / "installer-boot-layout").write_text(args.boot_layout + "\n")
            # Keep volume-dependent layers out of the ordinary installer cache.
            options.append("--layers=false")
        kind, parent = args.kind, args.parent
        if kind != "installer":
            parent = args.image + "-common"
            build("common", parent, None, directory, lock, args=tuple(options))
            if get_inventory(parent) != manifest["common_inventory"]:
                raise ValueError("Common package inventory differs from the build-input lock")
            if kind == "payload":
                kind = "gnome"
            elif not has_plasma:
                # Development bootstrap until the first combined retention.
                build(kind, args.image, parent, directory, lock, refresh=True, args=options)
                return
        options += [item for label in args.label for item in ("--label", label)]
        build(kind, args.image, parent, directory, lock, args=options)
    if args.kind in ("payload", "plasma") and get_inventory(args.image) != lock["inputs"][args.kind + "_inventory"]:
        raise ValueError("Payload package inventory differs from the build-input lock")


def base_for(config):
    reference = f"quay.io/fedora/fedora-bootc:{config['fedora']}"
    data = json.loads(output("skopeo", "inspect", "--raw", f"docker://{reference}"))
    [manifest] = [item for item in data["manifests"]
                  if item["platform"]["architecture"] == "amd64" and item["platform"]["os"] == "linux"]
    return reference.split(":")[0] + "@" + manifest["digest"]


def collect(snapshot, draft, config, base, common, payload, plasma):
    lock = {"schema": 1, "inputs": config | {"base": base, "recipe": recipe()}}
    lock["inputs"]["transactions"] = {
        name: json.loads((snapshot / name / "transaction.json").read_text()) for name in sorted(TRANSACTIONS | {"plasma"})
    }
    lock["inputs"]["common_inventory"] = get_inventory(common)
    lock["inputs"]["payload_inventory"] = get_inventory(payload)
    lock["inputs"]["plasma_inventory"] = get_inventory(plasma)
    verify_snapshot(lock, snapshot)
    draft.write_bytes(canonical(lock))


def refresh(args):
    config = json.loads(CONFIG.read_text())
    base = base_for(config)
    snapshot = args.snapshot.resolve()
    snapshot.mkdir(parents=True)
    lock = {"inputs": {"base": base}}
    payload = "localhost/mertensiaos:input-refresh"
    common = "localhost/mertensiaos:common-input-refresh"
    build("common", common, None, snapshot, lock, refresh=True, args=("--jobs", args.jobs))
    build("gnome", payload, common, snapshot, lock, refresh=True)
    build("installer", "localhost/mertensiaos:installer-input-refresh", payload, snapshot, lock, refresh=True)
    plasma = "localhost/mertensiaos:plasma-input-refresh"
    build("plasma", plasma, common, snapshot, lock, refresh=True)
    collect(snapshot, args.draft, config, base, common, payload, plasma)


def retained_digest(tag):
    command = ["skopeo", "inspect", "--no-tags", "--format", "{{.Digest}}", f"docker://{tag}"]
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    if not result.returncode:
        return result.stdout.strip()
    if re.search(r"manifest[ _]unknown|name[ _]unknown", result.stderr, re.I):
        return None
    raise ValueError(f"Unable to check the retained bundle: {result.stderr.strip()}")


def publish_bundle(lock, args, tag):
    with tempfile.TemporaryDirectory(prefix="mertensia-bundle-") as work:
        context = Path(work) / "image"
        context.mkdir()
        # Reuse the same inode for identical artifacts across transactions.
        files = {}
        lines = ["FROM scratch"]
        for name, transaction in sorted(lock["inputs"]["transactions"].items()):
            group = context / name
            group.mkdir()
            for item in transaction["packages"]:
                path = group / item["file"]
                previous = files.get(item["sha256"])
                if previous:
                    os.link(previous, path)
                else:
                    shutil.copyfile(args.snapshot / name / item["file"], path)
                    os.utime(path, (0, 0))
                    files[item["sha256"]] = path
            os.utime(group, (0, 0))
            if transaction["packages"]:
                lines.append(f"COPY {name}/ /rpms/{name}/")
        (context / "Containerfile").write_text("\n".join(lines) + "\n")
        local = "localhost/mertensiaos:input-bundle"
        run("podman", "build", "--network=none", "--timestamp=0", "-t", local, str(context))
        result = Path(work) / "digest"
        run("podman", "push", "--digestfile", str(result), local, f"docker://{tag}")
        return result.read_text().strip()


def retain(args):
    lock = json.loads(args.draft.read_text())
    if LOCK.exists():
        previous = read_lock()
        if previous["inputs"] == lock["inputs"]:
            print("Build inputs are unchanged")
            return
    verify_snapshot(lock, args.snapshot)
    tag = f"{REPOSITORY}:lock-{input_id(lock)}"
    retained = retained_digest(tag) or publish_bundle(lock, args, tag)
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", retained):
        raise ValueError("Invalid retained bundle digest")
    lock["bundle"] = f"{REPOSITORY}@{retained}"
    # Check the anonymously readable retention copy before changing the Git lock.
    with tempfile.TemporaryDirectory(prefix="mertensia-bundle-check-") as work:
        run("skopeo", "inspect", "--raw", "--no-creds", f"docker://{lock['bundle']}")
        directory = Path(work)
        acquire(lock, directory)
        verify_snapshot(lock, directory)
    temporary = LOCK.with_suffix(".tmp")
    temporary.write_bytes(canonical(lock))
    temporary.replace(LOCK)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    build_parser = commands.add_parser("build")
    build_parser.add_argument("kind", choices=("payload", "plasma", "installer"))
    build_parser.add_argument("image")
    build_parser.add_argument("--parent")
    build_parser.add_argument("--source")
    build_parser.add_argument("--target")
    build_parser.add_argument("--mode", choices=("development", "production"), default="development")
    build_parser.add_argument("--boot-layout", choices=("ostree", "sealed-composefs"), default="ostree")
    build_parser.add_argument("--snapshot", type=Path)
    build_parser.add_argument("--jobs", default="2")
    build_parser.add_argument("--no-cache", action="store_true", help="rebuild every container layer")
    build_parser.add_argument("--label", action="append", default=[])
    for action in ("refresh", "retain"):
        command = commands.add_parser(action)
        command.add_argument("snapshot", type=Path)
        command.add_argument("draft", type=Path)
        if action == "refresh":
            command.add_argument("--jobs", default="2")
    commands.add_parser("revision")
    commands.add_parser("check-retention")
    get = commands.add_parser("get")
    get.add_argument("name", choices=("base", "fedora", "chunkah", "image_builder", "build_epoch"))
    args = cli.parse_args()
    try:
        if args.action == "build":
            if args.kind == "installer" and not args.parent:
                cli.error("installer builds require --parent")
            if args.kind != "installer" and args.parent:
                cli.error("only installer builds accept --parent")
            normal_build(args)
        elif args.action == "refresh":
            refresh(args)
        elif args.action == "retain":
            retain(args)
        elif args.action == "revision":
            print(input_id(read_lock()))
        elif args.action == "check-retention":
            run("skopeo", "inspect", "--raw", "--no-creds", f"docker://{read_lock()['bundle']}")
        elif args.name == "build_epoch":
            print(BUILD_EPOCH)
        else:
            print(read_lock()["inputs"][args.name])
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        cli.exit(1, f"Build inputs: {error}\n")


if __name__ == "__main__":
    main()
