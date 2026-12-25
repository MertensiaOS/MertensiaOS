#!/usr/bin/env python3
"""Build a signed UKI and public enrollment materials for a boot test."""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile


def run(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def require_strict_verity(command_line):
    command_line = command_line.rstrip(b"\0")
    if b"\0" in command_line:
        raise ValueError("sealed UKI has an embedded NUL in its command line")
    arguments = [arg.encode() for arg in shlex.split(command_line.decode())]
    if b"--" in arguments:
        arguments = arguments[: arguments.index(b"--")]
    preferred = [
        arg for arg in arguments if arg.split(b"=", 1)[0] == b"composefs.digest"
    ]
    legacy = [arg for arg in arguments if arg.split(b"=", 1)[0] == b"composefs"]
    if (
        len(preferred) != 1
        or not re.fullmatch(
            rb"composefs\.digest=v1-sha512-12:[0-9a-f]{128}", preferred[0]
        )
        or preferred[0] not in command_line.split()
        or len(legacy) > 1
        or any(not re.fullmatch(rb"composefs=[0-9a-f]{128}", arg) for arg in legacy)
    ):
        raise ValueError(
            "sealed UKI must require fs-verity for every composefs boot digest"
        )


def verify_pcr_policies(data, public_key, directory):
    """Require distinct PCR 11 policies for initrd unlock and running-system reseal."""
    policies = json.loads(data.rstrip(b"\0"))
    entries = policies.get("sha256") if isinstance(policies, dict) else None
    if not isinstance(entries, list) or len(entries) != 2:
        raise ValueError("expected two SHA-256 PCR policies")
    seen = set()
    signature = directory / "policy.sig"
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or entry.get("pcrs") != [11]
            or not isinstance(entry.get("pol"), str)
            or not re.fullmatch("[0-9a-f]{64}", entry["pol"])
            or entry["pol"] in seen
            or not isinstance(entry.get("sig"), str)
        ):
            raise ValueError("invalid or duplicate PCR 11 policy")
        seen.add(entry["pol"])
        signature.write_bytes(base64.b64decode(entry["sig"], validate=True))
        run(
            "openssl",
            "dgst",
            "-sha256",
            "-verify",
            public_key,
            "-signature",
            signature,
            input=bytes.fromhex(entry["pol"]),
            capture_output=True,
        )


def build(args):
    output = args.output.resolve()
    if output.exists():
        raise ValueError("choose a new output directory")
    sealed_root = args.sealed_root.resolve() if args.sealed_root else None
    if sealed_root and any(
        path.resolve().is_relative_to(sealed_root)
        for path in (output, args.secure_boot_key, args.pcr_key)
    ):
        raise ValueError("keep signing keys and output outside the rootfs being sealed")
    if not sealed_root:
        command_line = args.cmdline.read_bytes().strip()
        if not command_line or b"\0" in command_line:
            raise ValueError(
                "a signed UKI requires a nonempty kernel command line without NUL bytes"
            )

    if sealed_root:
        boot_inputs = (
            args.kernel_directory / "vmlinuz",
            args.kernel_directory / "initramfs.img",
        )
    else:
        boot_inputs = (args.kernel, args.initramfs, args.cmdline, args.os_release)
    public_inputs = (
        *boot_inputs,
        args.stub,
        args.bootloader,
        args.shim,
        args.mok_manager,
    )
    for key in (args.secure_boot_key, args.pcr_key):
        if any(
            path is not None and path.exists() and path.samefile(key)
            for path in public_inputs
        ):
            raise ValueError(
                "a private signing key cannot also be an embedded boot input"
            )

    with tempfile.TemporaryDirectory(prefix=".uki-", dir=output.parent) as directory:
        # ukify writes the unsigned EFI image before signing. Keep that large
        # file on the output filesystem as well, including on hosts with RAM-backed /tmp.
        signing_environment = {**os.environ, "TMPDIR": directory}
        staging = Path(directory) / "enrollment"
        staging.mkdir()
        uki = staging / "mertensiaos.efi"
        certificate = staging / "mertensia-mok.der"
        pcr_public = staging / "mertensia-pcr11.pem"
        secure_boot_public = run(
            "openssl",
            "x509",
            "-in",
            args.secure_boot_certificate,
            "-noout",
            "-pubkey",
            capture_output=True,
        ).stdout
        run("openssl", "pkey", "-in", args.pcr_key, "-pubout", "-out", pcr_public)
        if pcr_public.read_bytes() == secure_boot_public:
            raise ValueError("use separate keys for Secure Boot and TPM policy signing")
        run(
            "openssl",
            "x509",
            "-in",
            args.secure_boot_certificate,
            "-outform",
            "DER",
            "-out",
            certificate,
        )
        phases = "enter-initrd"
        if sealed_root or args.require_fs_verity:
            phases += ",enter-initrd:leave-initrd:sysinit:ready"
        signing = [
            "--config=/dev/null",
            "--signtool",
            "sbsign",
            "--secureboot-private-key",
            args.secure_boot_key.resolve(),
            "--secureboot-certificate",
            args.secure_boot_certificate.resolve(),
            "--pcr-private-key",
            args.pcr_key.resolve(),
            "--pcr-public-key",
            pcr_public,
            "--pcr-banks",
            "sha256",
            "--phases",
            phases,
            "--output",
            uki,
        ]
        if args.stub:
            signing.extend(("--stub", args.stub.resolve()))
        if sealed_root:
            run(
                "bootc",
                "container",
                "ukify",
                "--rootfs",
                sealed_root,
                "--kernel-dir",
                args.kernel_directory.resolve(),
                "--",
                *signing,
                env=signing_environment,
            )
        else:
            cmdline = Path(directory) / "cmdline"
            cmdline.write_bytes(command_line)
            run(
                "ukify",
                "build",
                "--linux",
                args.kernel,
                "--initrd",
                args.initramfs,
                "--cmdline",
                f"@{cmdline}",
                "--os-release",
                f"@{args.os_release}",
                *signing,
                env=signing_environment,
            )
        run("sbverify", "--cert", args.secure_boot_certificate, uki)
        if sealed_root or args.require_fs_verity:
            cmdline_section = Path(directory) / "sealed-cmdline"
            embedded_key = Path(directory) / "embedded.pem"
            policies = Path(directory) / "policies.json"
            run(
                "ukify",
                "inspect",
                uki,
                "--config=/dev/null",
                f"--section=.cmdline:binary@{cmdline_section}",
                f"--section=.pcrpkey:binary@{embedded_key}",
                f"--section=.pcrsig:binary@{policies}",
            )
            require_strict_verity(cmdline_section.read_bytes())
            if embedded_key.read_bytes().rstrip(b"\0") != pcr_public.read_bytes():
                raise ValueError("unexpected PCR public key embedded in the UKI")
            verify_pcr_policies(policies.read_bytes(), pcr_public, Path(directory))
        if args.bootloader:
            loader = staging / "systemd-bootx64.efi"
            run(
                "sbsign",
                "--key",
                args.secure_boot_key,
                "--cert",
                args.secure_boot_certificate,
                "--output",
                loader,
                args.bootloader,
            )
            run("sbverify", "--cert", args.secure_boot_certificate, loader)
        if args.shim:
            # x86-64 Fedora shim finds its loader and MokManager next to itself.
            esp = staging / "esp" / "EFI"
            fallback = esp / "BOOT"
            fallback.mkdir(parents=True)
            (esp / "Linux").mkdir()
            shutil.copyfile(args.shim, fallback / "BOOTX64.EFI")
            shutil.copyfile(args.mok_manager, fallback / "mmx64.efi")
            shutil.copyfile(loader, fallback / "grubx64.efi")
            shutil.copyfile(uki, esp / "Linux" / uki.name)
            shutil.copyfile(certificate, staging / "esp" / certificate.name)
        # Reserve the name without overwriting another build.
        output.mkdir()
        try:
            staging.rename(output)
        except OSError:
            output.rmdir()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("secure-boot-certificate", "secure-boot-key", "pcr-key", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("kernel", "initramfs", "cmdline", "os-release"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument(
        "--sealed-root", type=Path, help="split bootc rootfs to seal with composefs"
    )
    parser.add_argument(
        "--require-fs-verity",
        action="store_true",
        help="validate a precomputed strict composefs digest in a standalone command line",
    )
    parser.add_argument(
        "--kernel-directory",
        type=Path,
        help="split vmlinuz and initramfs.img directory named after the kernel version",
    )
    parser.add_argument(
        "--stub", type=Path, help="override the build host's systemd EFI stub"
    )
    parser.add_argument(
        "--bootloader",
        type=Path,
        help="sign and verify a systemd-boot EFI binary alongside the UKI",
    )
    parser.add_argument(
        "--shim",
        type=Path,
        help="build a test ESP tree using a trusted Fedora x86-64 shim",
    )
    parser.add_argument(
        "--mok-manager", type=Path, help="the matching x86-64 MokManager binary"
    )
    args = parser.parse_args()
    if (args.shim is None) != (args.mok_manager is None) or (
        args.shim and not args.bootloader
    ):
        parser.error(
            "--shim and --mok-manager must be supplied together with --bootloader"
        )
    standalone = (args.kernel, args.initramfs, args.cmdline, args.os_release)
    if args.sealed_root:
        if not args.kernel_directory or any(standalone):
            parser.error(
                "--sealed-root requires --kernel-directory and the rootfs supplies the boot configuration"
            )
    elif args.kernel_directory or not all(standalone):
        parser.error(
            "provide --sealed-root with --kernel-directory, or --kernel, --initramfs, --cmdline and --os-release"
        )
    try:
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"UKI prototype: {error}\n")


if __name__ == "__main__":
    main()
