"""Privileged live-installer orchestration and command-line entry point.

The UI consumes one JSON object per line. Recovery confirmation is handled by
recovery.py, which retains temporary keys until unlock methods are verified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from . import commands, constants, deployment, devices, recovery


def install(
    requested_disk: str, expected_disk: Any, *, recovery_key_only: bool = False
) -> None:
    check = devices.requirements()
    if not check["ok"]:
        if check.get("memory_ok") is False:
            raise commands.InstallError(
                "Installation requires at least 3 GiB of RAM; 4 GiB is recommended. "
                f"This computer has {check['memory_bytes'] / 1024**3:.1f} GiB of usable memory."
            )
        raise commands.InstallError(
            "Installation requires x86_64 UEFI, enabled Secure Boot, and a usable TPM 2.0 device."
        )
    disk = devices.resolve_selected_disk(requested_disk)
    devices.assert_confirmed_disk(disk, expected_disk)
    config = deployment.load_config()
    sealed = config.get("BOOT_LAYOUT") == "sealed-composefs"
    source, image_size = deployment.installation_source(config)
    if sealed:
        certificate = deployment.check_sealed_source(source)
        recovery_key_only = True
    # Reject clearly undersized disks before erasure. Recheck actual free
    # space after formatting to account for LUKS and filesystem overhead.
    deployment.check_target_space(image_size, disk["size"] - 3 * 1024**3)
    if config.get("BUILD_MODE", "development") == "production":
        # Fail before disk modification if the signed update target is unreachable.
        commands.run(["skopeo", "inspect", "docker://" + config["TARGET_IMAGE"]])
        if (
            sealed
            and deployment.sealed_certificate("docker://" + config["TARGET_IMAGE"])
            != certificate
        ):
            raise commands.InstallError(
                "The update target does not use the installation's Secure Boot certificate."
            )
    recovery.state_root()
    if (constants.STATE_ROOT / f"disk-{disk['device_id']}").exists():
        raise commands.InstallError(
            "Recovery state already exists for this disk. Use resume or recover before installing again."
        )

    work: Path | None = None
    state: dict[str, Any] | None = None
    mapper = Path("/dev/mapper") / constants.MAPPER_NAME
    root_part = ""
    try:
        with ExitStack() as cleanup:
            commands.emit(
                "phase",
                id="partition",
                message="Preparing the selected disk",
                progress=0.05,
            )
            # Recheck immediately before the first destructive command. Do not force
            # wipefs past its own protection against mounted filesystems.
            devices.assert_workspace_idle()
            devices.assert_disk_idle(disk)
            commands.run(["wipefs", "--all", disk["path"]])
            commands.run(["sgdisk", "--zap-all", disk["path"]])
            commands.run(
                [
                    "sgdisk",
                    "--new=1:1MiB:+1GiB",
                    "--typecode=1:ef00",
                    "--change-name=1:Mertensia EFI",
                    disk["path"],
                ]
            )
            if sealed:
                commands.run(
                    [
                        "sgdisk",
                        "--new=2:0:0",
                        "--typecode=2:8304",
                        "--change-name=2:Mertensia root",
                        disk["path"],
                    ]
                )
            else:
                commands.run(
                    [
                        "sgdisk",
                        "--new=2:0:+2GiB",
                        "--typecode=2:ea00",
                        "--change-name=2:Mertensia boot",
                        disk["path"],
                    ]
                )
                commands.run(
                    [
                        "sgdisk",
                        "--new=3:0:0",
                        "--typecode=3:8309",
                        "--change-name=3:Mertensia root",
                        disk["path"],
                    ]
                )
            commands.run(["partprobe", disk["path"]])
            commands.run(["udevadm", "settle"])
            efi_part = devices.partition_path(disk["path"], 1)
            boot_part = None if sealed else devices.partition_path(disk["path"], 2)
            root_part = devices.partition_path(disk["path"], 2 if sealed else 3)

            commands.emit(
                "phase",
                id="encrypt",
                message="Encrypting the system volume",
                progress=0.15,
            )
            commands.run(["mkfs.fat", "-F", "32", "-n", "MERT-EFI", efi_part])
            if boot_part:
                commands.run(["mkfs.ext4", "-F", "-L", "mertensia-boot", boot_part])
            fingerprint = (
                hashlib.sha256(certificate).hexdigest().upper() if sealed else None
            )
            work, state = recovery.new_state(
                disk,
                root_part,
                recovery_key_only=recovery_key_only,
                mok_fingerprint=fingerprint,
            )
            setup_key = work / "setup.key"
            recovery_file = work / "recovery.key"
            commands.run(
                [
                    "cryptsetup",
                    "luksFormat",
                    "--type",
                    "luks2",
                    "--batch-mode",
                    "--uuid",
                    state["luks_uuid"],
                    "--key-file",
                    str(setup_key),
                    root_part,
                ]
            )
            state["phase"] = "encrypted"
            recovery.save_state(work, state)
            commands.run(
                [
                    "cryptsetup",
                    "open",
                    "--key-file",
                    str(setup_key),
                    root_part,
                    constants.MAPPER_NAME,
                ]
            )
            cleanup.callback(
                commands.run, ["cryptsetup", "close", constants.MAPPER_NAME]
            )
            commands.run(
                ["mkfs.ext4", "-F", "-O", "verity", "-L", "mertensia-root", str(mapper)]
            )

            commands.run(
                [
                    "cryptsetup",
                    "luksAddKey",
                    "--key-file",
                    str(setup_key),
                    "--new-keyfile",
                    str(recovery_file),
                    root_part,
                ]
            )
            if not recovery_key_only:
                commands.run(
                    [
                        "systemd-cryptenroll",
                        "--unlock-key-file=" + str(setup_key),
                        "--tpm2-device=auto",
                        "--tpm2-pcrs=7",
                        root_part,
                    ]
                )

            commands.emit(
                "phase", id="install", message="Installing MertensiaOS", progress=0.30
            )
            constants.MOUNTPOINT.mkdir(parents=True, exist_ok=True)
            commands.run(["mount", str(mapper), str(constants.MOUNTPOINT)])
            cleanup.callback(
                commands.run, ["umount", "--recursive", str(constants.MOUNTPOINT)]
            )
            if sealed:
                bootc_args = [
                    "--composefs-backend",
                    "--bootloader",
                    "systemd",
                    "--generic-image",
                    "--root-mount-spec",
                    "",
                    "--boot-mount-spec",
                    "",
                ]
            else:
                (constants.MOUNTPOINT / "boot/efi").mkdir(parents=True, exist_ok=True)
                commands.run(["mount", boot_part, str(constants.MOUNTPOINT / "boot")])
                cleanup.callback(
                    commands.run,
                    ["umount", "--recursive", str(constants.MOUNTPOINT / "boot")],
                )
                (constants.MOUNTPOINT / "boot/efi").mkdir(parents=True, exist_ok=True)
                commands.run(
                    ["mount", efi_part, str(constants.MOUNTPOINT / "boot/efi")]
                )
                cleanup.callback(
                    commands.run,
                    ["umount", "--recursive", str(constants.MOUNTPOINT / "boot/efi")],
                )
                root_uuid = commands.run(
                    ["blkid", "-s", "UUID", "-o", "value", str(mapper)], capture=True
                ).stdout.strip()
                boot_uuid = commands.run(
                    ["blkid", "-s", "UUID", "-o", "value", boot_part], capture=True
                ).stdout.strip()
                luks_uuid = commands.run(
                    ["cryptsetup", "luksUUID", root_part], capture=True
                ).stdout.strip()
                if luks_uuid != state["luks_uuid"]:
                    raise commands.InstallError(
                        "The formatted LUKS UUID does not match the retained recovery state."
                    )
                bootc_args = [
                    "--root-mount-spec",
                    "UUID=" + root_uuid,
                    "--boot-mount-spec",
                    "UUID=" + boot_uuid,
                    "--karg",
                    "rd.luks.uuid=luks-" + luks_uuid,
                    "--karg",
                    "rd.luks.name=" + luks_uuid + "=" + constants.MAPPER_NAME,
                    "--karg",
                    "rd.luks.options=" + luks_uuid + "=tpm2-device=auto",
                ]
            args = [
                "bootc",
                "install",
                "to-filesystem",
                "--source-imgref",
                source,
                "--target-imgref",
                config["TARGET_IMAGE"],
                "--skip-finalize",
            ]
            if config.get("BUILD_MODE", "development") == "production":
                args += ["--enforce-container-sigpolicy", "--run-fetch-check"]
            else:
                if sealed:
                    args.append("--enforce-container-sigpolicy")
                args.append("--skip-fetch-check")
            deployment.install_image(
                constants.MOUNTPOINT,
                image_size,
                [*args, *bootc_args, str(constants.MOUNTPOINT)],
            )
            if sealed:
                deployment.install_shim(efi_part, certificate, config["TARGET_IMAGE"])
            else:
                deployment.configure_installed_system(constants.MOUNTPOINT, luks_uuid)
            state["phase"] = "installed"
            recovery.save_state(work, state)
        # ExitStack unmounts children before parents and closes the mapping.
        # Verify/confirm recovery and report success only after checked cleanup.
        recovery.finish_install(work, state)
    except (commands.InstallError, OSError) as error:
        if work and state and work.exists():
            raise commands.InstallError(
                f"{error}\n{recovery.recovery_notice(state)}"
            ) from error
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("probe")
    sub.add_parser("list-disks")
    install_parser = sub.add_parser("install")
    install_parser.add_argument("--disk", required=True)
    install_parser.add_argument("--expected-disk", required=True, type=json.loads)
    install_parser.add_argument(
        "--recovery-key-only",
        action="store_true",
        help="Require the root recovery key at each boot",
    )
    for command in ("resume", "recover", "discard-prepared"):
        recovery_parser = sub.add_parser(command)
        recovery_parser.add_argument("--disk", required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        commands.emit("error", message="The installer helper must run as root.")
        return 1
    try:
        if args.command == "probe":
            config = deployment.load_config()
            commands.emit(
                "requirements",
                sealed_composefs=config.get("BOOT_LAYOUT") == "sealed-composefs",
                **devices.requirements(),
            )
        elif args.command == "list-disks":
            commands.emit("disks", disks=devices.list_disks())
        else:
            with recovery.installer_lock():
                if args.command == "install":
                    install(
                        args.disk,
                        args.expected_disk,
                        recovery_key_only=args.recovery_key_only,
                    )
                elif args.command == "discard-prepared":
                    recovery.discard_prepared(args.disk)
                else:
                    recovery.resume(args.disk, recovery_only=args.command == "recover")
        return 0
    except (
        commands.InstallError,
        subprocess.CalledProcessError,
        OSError,
        json.JSONDecodeError,
    ) as error:
        message = str(error)
        if isinstance(error, subprocess.CalledProcessError):
            command = Path(str(error.cmd[0])).name if error.cmd else "command"
            message = f"{command} failed while installing. The selected disk may be partially modified."
        commands.emit("error", message=message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
