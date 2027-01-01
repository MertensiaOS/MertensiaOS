#!/usr/bin/python3
"""Build-only desktop policy, shared by payload and installer after RPM installs."""

from fnmatch import fnmatchcase
from pathlib import Path
import argparse
import stat
import subprocess
import tempfile


# Package families are intentional: remove every foreign-architecture emulator
# and every SSSD provider together. Never ask DNF to autoremove their libraries.
EXCLUDED = (
    "openssh-server",
    "sssd",
    "sssd-*",
    "adcli",
    "adcli-selinux",
    "qemu-user-static",
    "qemu-user-static-*",
    "NetworkManager-cloud-setup",
    "cloud-utils-growpart",
    "WALinuxAgent-udev",
    "gnome-tour",
    "nfs-utils",
    "gnome-software-rpm-ostree",
    "gnome-software-fedora-langpacks",
    "passim",
)
MASKED = (
    "sshd.service",
    "sshd.socket",
    "sshd@.service",
    "sssd.service",
    "nm-cloud-setup.service",
    "nm-cloud-setup.timer",
    "nfs-server.service",
    "dnf5daemon-server.service",
    "flatpak-add-fedora-repos.service",
    "rpm-ostree-countme.timer",
    "rpm-ostree-countme.service",
    "passim.service",
)


def inventory():
    return set(
        subprocess.check_output(
            ["rpm", "-qa", "--qf", "%{NAME}\\n"], text=True
        ).splitlines()
    )


def excluded(name):
    return any(fnmatchcase(name, pattern) for pattern in EXCLUDED)


def drop_setuid(root: Path, *, installer: bool):
    # Keep the RPM files available to root. New setuid paths must fail the
    # independent image check until their role has been reviewed.
    paths = [
        "usr/bin/chage",
        "usr/bin/chfn",
        "usr/bin/chsh",
        "usr/bin/gpasswd",
        "usr/bin/newgrp",
        "usr/bin/passwd",
        "usr/bin/su",
        "usr/bin/pam_timestamp_check",
        "usr/bin/unix_chkpwd",
        "usr/bin/mount",
        "usr/bin/mount.nfs",
        "usr/bin/umount",
        "usr/bin/grub2-set-bootflag",
        "usr/lib/polkit-1/polkit-agent-helper-1",
        "opt/brave.com/brave-origin/chrome-sandbox",
    ]
    if installer:
        paths.append("usr/bin/fusermount")
    for name in paths:
        path = root / name
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISREG(mode) and mode & stat.S_ISUID:
            path.chmod(stat.S_IMODE(mode) & ~stat.S_ISUID)


def install_modules(modules):
    flags = [arg for module in modules for arg in ("-i", module)]
    active = Path("/etc/selinux/targeted/active")
    filesystem = subprocess.check_output(["stat", "-f", "-c", "%T", active], text=True)
    if filesystem.strip() != "fuse":
        subprocess.run(["semodule", "-n", *flags], check=True)
        return

    # fuse-overlayfs cannot reliably rename a populated lower-layer store
    # during libsemanage's commit. Only redirect the module store. The compiled
    # policy and file contexts still go directly to the system policy root.
    with tempfile.TemporaryDirectory() as store:
        staged = Path(store) / "targeted/active"
        staged.parent.mkdir()
        subprocess.run(["cp", "-a", active, staged], check=True)
        subprocess.run(["semodule", "-n", "-S", store, *flags], check=True)
        subprocess.run(["cp", "-aT", staged, active], check=True)


def clean_kernel_artifacts(root: Path):
    # Fedora kernel RPMs may leave symbol versions in /boot and an empty
    # scriptlet directory in /var. Keep all other bootc lint findings visible.
    for symbols in (root / "boot").glob("symvers-*.xz"):
        symbols.unlink()
    state = root / "var/lib/rpm-state/kernel"
    if state.exists():
        state.rmdir()


def clean_selinux_artifacts(root: Path):
    # RPM updates can recreate these empty directories. At boot tmpfiles
    # creates /run/setrans and links /var/lib/selinux to the live policy store.
    setrans = root / "run/setrans"
    if setrans.exists():
        setrans.rmdir()
    store = root / "var/lib/selinux"
    if store.is_symlink() or not store.exists():
        return
    temporary = store / "tmp"
    if temporary.exists():
        temporary.rmdir()
    store.rmdir()


def clean(*, installer=False):
    before = inventory()
    removing = sorted(name for name in before if excluded(name))
    if removing:
        # Refuse dependency cascades BEFORE changing the image. RPM verifies
        # that this exact set can be erased without breaking installed requires.
        subprocess.run(["rpm", "-e", "--test", *removing], check=True)
        print("Desktop removal set: " + ", ".join(removing), flush=True)
        subprocess.run(
            [
                "dnf",
                "-y",
                "--setopt=clean_requirements_on_remove=False",
                "remove",
                *removing,
            ],
            check=True,
        )
        after = inventory()
        if before - after != set(removing) or after - before:
            raise RuntimeError("DNF changed packages outside the reviewed removal set")
    # nfs-utils erasure scriptlets disable this shared target even though its
    # owning client package remains. Preserve client startup and GSS helpers.
    subprocess.run(["systemctl", "enable", "nfs-client.target"], check=True)
    # A mask also blocks manual, dependency and D-Bus systemd activation.
    for unit in MASKED:
        if Path("/usr/lib/systemd/system", unit).exists():
            subprocess.run(["systemctl", "disable", unit], check=True)
    subprocess.run(["systemctl", "mask", *MASKED], check=True)
    # D-Bus can use Exec= without systemd: eliminate that fallback as well.
    Path("/usr/share/dbus-1/system-services/org.rpm.dnf.v0.service").unlink(
        missing_ok=True
    )
    # Remove the packaged wheel-user implicit YES. Our image rule denies all
    # DNF daemon actions, including a daemon started directly by an administrator.
    Path("/usr/share/polkit-1/rules.d/org.rpm.dnf.v0.rules").unlink(missing_ok=True)
    # libpolkit-agent connects to the system service for PAM verification.
    subprocess.run(["systemctl", "enable", "polkit-agent-helper.socket"], check=True)
    clean_kernel_artifacts(Path("/"))
    drop_setuid(Path("/"), installer=installer)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer", action="store_true")
    parser.add_argument("--selinux-module", action="append")
    args = parser.parse_args()
    clean(installer=args.installer)
    if args.selinux_module:
        install_modules(args.selinux_module)
    clean_selinux_artifacts(Path("/"))
