"""Image policy, scratch-space checks, and installed deployment configuration."""

from __future__ import annotations

import base64
import json
import re
import shutil
import ssl
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import commands, constants

SHIM_FILES = Path("/boot/efi/EFI/fedora")
SHIM_PACKAGES = Path("/usr/lib/efi/shim")


def shim_directory() -> Path:
    # Live media can omit /boot/efi while retaining Fedora's packaged binaries.
    def complete(path):
        return all((path / name).is_file() for name in ("shimx64.efi", "mmx64.efi"))

    if complete(SHIM_FILES):
        return SHIM_FILES
    pairs = [path for path in SHIM_PACKAGES.glob("*/EFI/fedora") if complete(path)]
    if len(pairs) != 1:
        raise commands.InstallError(
            "Expected one matching Fedora shim and MokManager pair on the live image."
        )
    return pairs[0]


def load_config(path: Path = constants.CONFIG) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    required = {"SOURCE_IMAGE", "TARGET_IMAGE"}
    missing = required.difference(result)
    if missing:
        raise commands.InstallError(
            f"Installer configuration is missing: {', '.join(sorted(missing))}"
        )
    mode = result.get("BUILD_MODE", "development")
    if result.get("BOOT_LAYOUT", "ostree") not in {"ostree", "sealed-composefs"}:
        raise commands.InstallError("Unknown installer boot layout.")
    if mode not in {"development", "production"}:
        raise commands.InstallError(
            "Installer BUILD_MODE must be development or production."
        )
    if mode == "production":
        repository = re.escape(constants.IMAGE_REPOSITORY)
        if not re.fullmatch(
            repository + r"(?:[:][\w][\w.-]{0,127}|@sha256:[a-f0-9]{64})",
            result["TARGET_IMAGE"],
        ):
            raise commands.InstallError(
                "Production TARGET_IMAGE must reference the MertensiaOS image repository."
            )
        source_references = (
            rf"(?:{repository}@sha256:|localhost/mertensiaos:iso-sha256-)[a-f0-9]{{64}}"
        )
        if not re.fullmatch(source_references, result["SOURCE_IMAGE"]):
            raise commands.InstallError(
                "Production SOURCE_IMAGE must reference a verified MertensiaOS payload."
            )
    return result


def sealed_certificate(source: str) -> bytes:
    config = commands.run(
        ["skopeo", "inspect", "--config", source], capture=True
    ).stdout
    try:
        labels = json.loads(config)["config"]["Labels"]
        if labels["io.github.mertensiaos.boot-layout"] != "sealed-composefs":
            raise ValueError("unexpected boot layout")
        encoded = labels["io.github.mertensiaos.mok-certificate"]
        if not isinstance(encoded, str) or len(encoded) > 8192:
            raise ValueError("invalid certificate size")
        certificate = base64.b64decode(encoded, validate=True)
        if not certificate:
            raise ValueError("empty certificate")
    except (ValueError, KeyError, TypeError) as error:
        raise commands.InstallError(
            "The selected image lacks sealed composefs enrollment metadata."
        ) from error
    return certificate


def check_sealed_source(source: str) -> bytes:
    certificate = sealed_certificate(source)
    # Reject invalid or expired enrollment data before the first disk write.
    pem = ssl.DER_cert_to_PEM_cert(certificate)
    parsed = commands.run(
        ["openssl", "x509", "-outform", "PEM"], input_text=pem, capture=True
    ).stdout
    if parsed != pem:
        raise commands.InstallError("Expected one DER-encoded enrollment certificate.")
    commands.run(["openssl", "x509", "-noout", "-checkend", "0"], input_text=pem)
    shim_directory()
    return certificate


def configure_sealed_esp(sysroot: Path, efi_partition: str, target: str) -> None:
    # The sealed root contains /boot/EFI, so GPT auto-discovery may skip
    # mounting the ESP. Persist the installer-selected partition across updates.
    try:
        partuuid = uuid.UUID(
            commands.run(
                ["blkid", "-s", "PARTUUID", "-o", "value", efi_partition], capture=True
            ).stdout.strip()
        )
    except ValueError as error:
        raise commands.InstallError("Invalid EFI partition identifier.") from error
    deploy = sysroot / "state/deploy"
    deployments = [p for p in deploy.iterdir() if re.fullmatch("[a-f0-9]{128}", p.name)]
    if len(deployments) != 1:
        raise commands.InstallError("Expected one initial composefs deployment.")
    etc = deployments[0] / "etc"
    if (
        not etc.is_dir()
        or etc.resolve()
        != sysroot.resolve() / "state/deploy" / deployments[0].name / "etc"
    ):
        raise commands.InstallError("Invalid composefs configuration directory.")
    from mertensia.boot_health.origin import require_signed_origin

    try:
        require_signed_origin(sysroot, deployments[0].name, target)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        raise commands.InstallError(
            "Could not preserve signed composefs origin."
        ) from error
    fstab = etc / "fstab"
    if fstab.is_symlink():
        raise commands.InstallError("Unsafe composefs fstab.")
    existing = fstab.read_text() if fstab.exists() else ""
    for line in existing.splitlines():
        fields = line.split()
        if (
            len(fields) >= 2
            and not fields[0].startswith("#")
            and fields[1] in ("/boot", "/efi", "/boot/efi")
        ):
            raise commands.InstallError("Conflicting EFI mount in the deployment.")
    with fstab.open("a") as stream:
        if existing and not existing.endswith("\n"):
            stream.write("\n")
        stream.write(
            f"PARTUUID={partuuid} /boot vfat umask=0077,nosuid,nodev,noexec 0 0\n"
        )


def install_shim(efi_partition: str, certificate: bytes, target: str) -> None:
    configure_sealed_esp(constants.MOUNTPOINT, efi_partition, target)
    with tempfile.TemporaryDirectory(
        prefix="esp-", dir=constants.STATE_ROOT
    ) as directory:
        commands.run(["mount", efi_partition, directory])
        try:
            boot = Path(directory) / "EFI/BOOT"
            loader = boot / "BOOTX64.EFI"
            if not loader.is_file():
                raise commands.InstallError(
                    "bootc did not install the systemd-boot EFI loader."
                )
            shim = shim_directory()
            shutil.copyfile(loader, boot / "grubx64.efi")
            shutil.copyfile(shim / "mmx64.efi", boot / "mmx64.efi")
            shutil.copyfile(shim / "shimx64.efi", loader)
            (Path(directory) / "mertensia-mok.der").write_bytes(certificate)
        finally:
            commands.run(["umount", directory])


def remove_root_fstab_entry(root: Path) -> None:
    fstab = root / "etc/fstab"
    if not fstab.exists():
        return
    kept = []
    for line in fstab.read_text(encoding="utf-8").splitlines():
        columns = line.split()
        if len(columns) >= 2 and columns[1] == "/":
            continue
        kept.append(line)
    fstab.write_text("\n".join(kept) + "\n", encoding="utf-8")


def configure_installed_system(sysroot: Path, luks_uuid: str) -> None:
    # bootc installs an OSTree deployment beneath the physical root. Its /etc
    # is the configuration used at boot; the physical root's /etc is not.
    deployment_name = commands.run(
        ["ostree", "admin", "--sysroot=" + str(sysroot), "--print-current-dir"],
        capture=True,
    ).stdout.strip()
    deployment = Path(deployment_name)
    if not deployment_name or not deployment.is_absolute():
        raise commands.InstallError("Could not locate the installed deployment.")
    deployment = deployment.resolve(strict=True)
    if not deployment.is_relative_to(sysroot.resolve() / "ostree/deploy"):
        raise commands.InstallError(
            "The installed deployment is outside the target sysroot."
        )
    if not (deployment / "etc").is_dir():
        raise commands.InstallError(
            "The installed deployment has no configuration directory."
        )
    remove_root_fstab_entry(deployment)
    (deployment / "etc/crypttab").write_text(
        f"{constants.MAPPER_NAME} UUID={luks_uuid} none tpm2-device=auto,x-initrd.attach\n",
        encoding="utf-8",
    )


def source_image_size(source: str) -> int:
    value = commands.run(
        ["podman", "image", "inspect", "--format", "{{.Size}}", source], capture=True
    ).stdout.strip()
    try:
        size = int(value)
    except ValueError as error:
        raise commands.InstallError(
            "Could not determine the installation image size."
        ) from error
    if size <= 0:
        raise commands.InstallError("Could not determine the installation image size.")
    return size


def installation_source(config: dict[str, str]) -> tuple[str, int]:
    if not constants.PAYLOAD_LAYOUT.exists():
        source = config["SOURCE_IMAGE"]
        return "containers-storage:" + source, source_image_size(source)

    source = "oci:" + str(constants.PAYLOAD_LAYOUT)
    value = config.get("SOURCE_IMAGE_SIZE", "")
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise commands.InstallError(
            "Could not determine the embedded installation image size."
        )
    commands.run(["skopeo", "inspect", "--raw", source], capture=True)
    return source, int(value)


def check_target_space(image_size: int, available: int) -> None:
    # Allow room for both the deployment and exported image layers, plus
    # filesystem metadata. They now share the encrypted target volume.
    required = 2 * image_size + 1024**3
    if available < required:
        need = (required + 1024**3 - 1) // 1024**3
        have = available // 1024**3
        raise commands.InstallError(
            f"Installation needs about {need} GiB of free disk space on the target system volume, "
            f"including temporary image data, but only {have} GiB is available. Choose a larger disk."
        )


def install_image(sysroot: Path, image_size: int, argv: list[str]) -> None:
    if not sysroot.is_mount():
        raise commands.InstallError(
            "The encrypted target system volume is not mounted."
        )
    check_target_space(image_size, shutil.disk_usage(sysroot).free)
    with tempfile.TemporaryDirectory(
        prefix=".mertensia-install-", dir=sysroot
    ) as scratch:
        # containers/image uses /var/tmp for large exported layer files. A
        # private bind mount redirects those files and TMPDIR to disk without
        # changing the live desktop's mounts. Self-bind scratch so bootc's
        # empty-root check sees an allowed mount point. The namespace disappears
        # before scratch is removed and the encrypted target is unmounted.
        # bootc mirrors /var/tmp from /proc/1/root during setup. Give it a PID
        # namespace and matching /proc so that mirror preserves our disk bind.
        # When its PID 1 exits, remaining storage helpers are killed too.
        commands.run(
            [
                "unshare",
                "--mount",
                "--pid",
                "--fork",
                "--kill-child=SIGKILL",
                "--mount-proc",
                "--propagation",
                "private",
                "--",
                "sh",
                "-eu",
                "-c",
                'mount --bind "$1" "$1"; mount --bind "$1" /var/tmp; '
                'shift; export TMPDIR=/var/tmp; exec "$@"',
                "mertensia-bootc",
                scratch,
                *argv,
            ]
        )
