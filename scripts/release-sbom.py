#!/usr/bin/env python3
"""Generate CycloneDX evidence for local MertensiaOS release images."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LICENSES = "/usr/share/licenses/mertensiaos"
BRANDING = "/usr/share/mertensia/branding"
PAM = "/usr/lib64/security/pam_mertensia_password.so"
APPLICATIONS = "/usr/lib/mertensia/python/mertensia"
NOTICES = (
    "/opt/brave.com/brave-origin/LICENSE",
    "/usr/share/licenses/plymouth/COPYING",
    "/usr/share/licenses/grub2-common/COPYING",
    "/usr/share/licenses/libavcodec-free/LICENSE.md",
    "/usr/share/licenses/libaom/PATENTS",
    "/usr/share/licenses/libdav1d/PATENTS",
    "/usr/share/licenses/rav1e-libs/PATENTS",
    "/usr/share/licenses/svt-av1-libs/PATENTS.md",
    "/usr/share/licenses/libvpx/LICENSE",
    "/usr/share/licenses/accountsservice/COPYING",
    "/usr/share/licenses/gnome-control-center/COPYING",
    "/usr/share/licenses/skopeo/LICENSE",
    "/usr/share/licenses/linux-firmware-whence/WHENCE",
    "/usr/share/licenses/amd-ucode-firmware/LICENSE.amd-ucode",
    "/usr/share/licenses/nvidia-gpu-firmware/LICENCE.nvidia",
)


def expected_files():
    sources = {
        f"{LICENSES}/{path.name}": path for path in (ROOT / "system/licenses").iterdir()
    }
    sources[f"{LICENSES}/LICENSE"] = ROOT / "LICENSE"
    for path in (ROOT / "LICENSES").iterdir():
        sources[f"{LICENSES}/{path.name}"] = path
    for directory in ("/usr/share/fonts/mertensia", f"{BRANDING}/fonts"):
        for name in ("Figtree-Variable.ttf", "OFL.txt"):
            sources[f"{directory}/{name}"] = ROOT / "branding/fonts" / name
    return {
        name: hashlib.sha256(path.read_bytes()).hexdigest()
        for name, path in sources.items()
    }


def request_for(desktop, role):
    paths = {PAM, APPLICATIONS, "/usr/share/mertensia/authselect/checksum", *NOTICES}
    if desktop == "plasma":
        paths.update(
            (
                "/etc/xdg/kwalletrc",
                "/etc/xdg/kscreenlockerrc",
                "/etc/xdg/kde-mimeapps.list",
                "/usr/share/licenses/qt6-qtwebengine",
                "/usr/share/licenses/qt6-qtbase",
            )
        )
    if role == "installer":
        paths.update(("/boot/efi/EFI", "/usr/lib/mertensia-installer/install.conf"))
    for manifest in ["payload"] + (["installer"] if role == "installer" else []):
        for _, destination in json.loads(
            (ROOT / f"scripts/{manifest}-files.json").read_text()
        ):
            paths.add(destination)
    if role == "installer":
        # configure-installer.sh consumes the template and retires payload launchers.
        paths.difference_update(
            (
                "/tmp/install.conf.in",
                "/etc/xdg/autostart/org.mertensia.BootHealth.desktop",
                "/etc/xdg/autostart/mertensia-firstboot.desktop",
                "/usr/share/applications/org.mertensia.Accounts.desktop",
            )
        )
    return {"paths": sorted(paths), "role": role, "plasma": desktop == "plasma"}


def verify_files(files, desktop, role):
    expected = expected_files()
    required = [*NOTICES, PAM, f"{APPLICATIONS}/__init__.py"]
    if role == "installer":
        required.extend(
            ("/usr/bin/mertensia-installer", f"{APPLICATIONS}/installer/__init__.py")
        )
    if desktop == "plasma":
        required.extend(
            f"/usr/share/licenses/qt6-qtwebengine/{name}"
            for name in ("LICENSE.Chromium", "LICENSE.md")
        )
    empty = hashlib.sha256(b"").hexdigest()
    for path, digest in expected.items():
        if digest == empty or files.get(path) != digest:
            raise ValueError(f"Missing or changed release file: {path}")
    for path in required:
        if path not in files or (
            not path.endswith("__init__.py") and files[path] == empty
        ):
            raise ValueError(f"Missing release file: {path}")


def properties(**values):
    return [
        {"name": f"mertensia:{key}", "value": value} for key, value in values.items()
    ]


def rpm_component(row):
    name, arch = row["NAME"], row["ARCH"]
    version = f"{row['EPOCHNUM']}:{row['VERSION']}-{row['RELEASE']}"
    if any(
        row[k] in ("", "(none)")
        for k in ("NAME", "ARCH", "VERSION", "RELEASE", "EPOCHNUM")
    ):
        raise ValueError(f"Incomplete RPM identity for {name}")
    component = {
        "type": "library",
        "name": name,
        "version": version,
        "bom-ref": f"rpm:{name}:{version}:{arch}",
        "properties": properties(
            arch=arch,
            vendor=row["VENDOR"],
            sourceRPM=row["SOURCERPM"],
            upstream=row["URL"],
            rpmLicense=row["LICENSE"],
        ),
    }
    if row["VENDOR"] not in ("", "(none)"):
        component["supplier"] = {"name": row["VENDOR"]}
    elif ".mertensia" in row["RELEASE"]:
        component["supplier"] = {"name": "MertensiaOS"}
    # Preserve RPM declarations verbatim, including legacy names and LicenseRefs.
    if row["LICENSE"] not in ("", "(none)"):
        component["licenses"] = [{"license": {"name": row["LICENSE"]}}]
    if row["bundled"]:
        component["components"] = [
            {
                "type": "library",
                "name": provide[8:-1],
                **({"version": version} if version not in ("", "(none)") else {}),
                "properties": properties(
                    rpmProvide=provide, licenseStatus="unresolved"
                ),
            }
            for provide, version in row["bundled"]
        ]
    return component


def file_component(path, digest, copies, spinner):
    component = {
        "type": "file",
        "name": path,
        "bom-ref": f"file:{path}",
        "hashes": [{"alg": "SHA-256", "content": digest}],
    }
    if path in (
        "/usr/share/fonts/mertensia/Figtree-Variable.ttf",
        f"{BRANDING}/fonts/Figtree-Variable.ttf",
    ):
        component["supplier"] = {"name": "The Figtree Project Authors"}
        component["licenses"] = [{"license": {"id": "OFL-1.1"}}]
        component["properties"] = properties(
            source="https://github.com/erikdkennedy/figtree"
        )
    elif path in copies:
        component["properties"] = properties(
            source=copies[path], package=spinner["bom-ref"]
        )
        for field in ("version", "supplier", "licenses"):
            if field in spinner:
                component[field] = spinner[field]
    elif path.startswith(APPLICATIONS + "/") or path == PAM:
        component["supplier"] = {"name": "MertensiaOS"}
        source = (
            "system/pam/pam_mertensia_password.c"
            if path == PAM
            else "src/mertensia" + path[len(APPLICATIONS) :]
        )
        component["properties"] = properties(source=source)
        component["licenses"] = [{"license": {"id": "MIT"}}]
    else:
        component["properties"] = properties(licenseStatus="unresolved")
    return component


def generate(desktop, version, role, image):
    [info] = json.loads(
        subprocess.check_output(["podman", "image", "inspect", "--", image])
    )
    labels = info["Config"]["Labels"]
    if labels.get("io.github.mertensiaos.desktop") != desktop:
        raise ValueError(f"Unexpected desktop label for {image}")
    image_id = info["Id"].removeprefix("sha256:")
    if not re.fullmatch("[0-9a-f]{64}", image_id):
        raise ValueError("Invalid Podman image ID")
    collector = (ROOT / "scripts/release-inventory.py").read_text()
    command = [
        "podman",
        "run",
        "--pull=never",
        "--rm",
        "--read-only",
        "--network=none",
        "-i",
        "--entrypoint",
        "/usr/bin/python3",
        image_id,
        "-I",
        "-c",
        collector,
    ]
    data = json.loads(
        subprocess.check_output(
            command, text=True, input=json.dumps(request_for(desktop, role))
        )
    )
    verify_files(data["files"], desktop, role)
    components = [rpm_component(p) for p in data["packages"]]
    if not components or len({c["bom-ref"] for c in components}) != len(components):
        raise ValueError("Empty or duplicate RPM inventory")
    [spinner] = [c for c in components if c["name"] == "plymouth-theme-spinner"]
    components.extend(
        file_component(path, digest, data["copies"], spinner)
        for path, digest in sorted(data["files"].items())
    )
    subject = {
        "type": "container",
        "name": f"mertensiaos-{desktop}-{role}",
        "version": version,
        "bom-ref": f"sha256:{image_id}",
        "properties": properties(
            desktop=desktop,
            role=role,
            image=image,
            imageID=image_id,
            manifestDigest=info.get("Digest") or "(none)",
            inputLock=labels.get("io.github.mertensiaos.input-lock") or "(none)",
            revision=labels.get("org.opencontainers.image.revision") or "(none)",
        ),
    }
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {"component": subject},
        "components": components,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", required=True, choices=("gnome", "plasma"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--installer-image")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.version.strip():
        parser.error("empty version")
    images = {"payload": args.image}
    if args.installer_image is not None:
        images["installer"] = args.installer_image
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output) as directory:
        for role, image in images.items():
            bom = generate(args.desktop, args.version, role, image)
            path = Path(directory) / f"mertensiaos-{args.desktop}-{role}.cdx.json"
            path.write_text(json.dumps(bom, indent=2) + "\n")
        for path in sorted(Path(directory).iterdir()):
            target = args.output / path.name
            path.replace(target)
            print(target)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"SBOM generation failed: Podman exited with status {exc.returncode}")
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"SBOM generation failed: {exc}")
