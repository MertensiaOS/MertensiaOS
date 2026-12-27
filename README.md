# MertensiaOS

[![Discord](https://img.shields.io/discord/1546401028751233094)](https://discord.gg/pcNcJQUP2J)

MertensiaOS is a Linux distribution with a choice of GNOME or KDE Plasma. It
encrypts the system volume, uses a TPM to unlock it and gives each user a
separately encrypted home directory managed by systemd-homed.

MertensiaOS uses the Fedora® 45 bootc base image, modifies selected packages and
adds third-party software. Neither the Fedora Project nor Red Hat provides,
supports or endorses MertensiaOS. The
[Fedora Project](https://fedoraproject.org/) distributes the original Fedora
Linux releases.

Both editions include Brave Origin and support Flatpak apps from Flathub. Signed
updates take effect on restart. If an update fails to boot,
[Greenboot](docs/boot-health.md) can restore the previous version. See the
[documentation index](docs/README.md) for user and developer guides.

## Install, update and recover

**Installation erases the entire target disk.** Back up your files first. You
need an x86_64 computer with UEFI, Secure Boot enabled, TPM 2.0, at least 3 GiB
of RAM (4 GiB recommended) and a disk of at least 24 GiB. MertensiaOS is under
development.

- [Install MertensiaOS](docs/installation.md) and save the root recovery key
  outside the live session. Enroll the boot certificate and use the key for the
  first boot. You can enable automatic TPM unlock after account setup.
- [Manage accounts](docs/accounts.md) and
  [update the OS and apps](docs/updates.md).
- [Recover a system or restore files](docs/recovery.md).

## Build a development image

Use a Linux x86_64 build host with rootful Podman, Bash, and enough disk space
for the payload, installer and ISO. Fedora is the supported build environment.
The ISO builder uses privileged containers and the rootful container store.

```sh
sudo dnf install podman bash
sudo bash scripts/iso-image.sh
```

This writes `output/installer/mertensiaos-installer.iso` (GNOME). To build
[KDE Plasma](docs/building.md#kde-plasma) alongside it, run
`sudo env MERTENSIA_DESKTOP=plasma bash scripts/iso-image.sh`.

Development images use a local update reference; they are intended for local
testing. For a direct development VM disk with a `testing` account, run
`sudo bash scripts/vm-image.sh`. That disk bypasses the ISO installer and is
never a release payload.

See [build configuration](docs/building.md) for image overrides, production
builds, signed payload requirements and build prerequisites.

## Run checks

On Fedora, install the desktop libraries used by the UI and tests:

```sh
sudo dnf install git python3 python3-gobject python3-cairo librsvg2 python3-dbus python3-pyyaml python3-rpm gjs gtk4 libadwaita openssl \
  libxcrypt systemd iso-codes xkeyboard-config kbd tzdata gcc pam-devel pkgconf-pkg-config gtk4-devel libadwaita-devel
python3 scripts/check-source.py
python3 tests/run_tests.py
```

The test runner fails if required tests are skipped. The CI workflow also builds
and lints the payload. [VM integration tests](docs/testing.md) build and boot
the actual installer with Secure Boot and a software TPM, using disposable
virtual disks. UI previews are documented in [branding](branding/README.md). The
shared Quiet Bloom boot splash, native unlock prompts, and graphical boot
acceptance checks are documented in [Plymouth](docs/plymouth.md).

## Help and contributions

Use [support channels](SUPPORT.md) for questions and bug reports, and read
[contributing](CONTRIBUTING.md) before opening a pull request. Use
[Conventional Commits](CONTRIBUTING.md#commit-messages-and-pr-titles) for commit
subjects and PR titles. Report vulnerabilities through the
[private security reporting channel](SECURITY.md).

## License

MertensiaOS-authored source is [MIT licensed](LICENSE) unless a file states
otherwise. The GNOME Settings integration has GPL-licensed files; upstream
patches, packaged components and the Figtree font retain their own licenses. See
[licensing and third-party components](THIRD_PARTY.md) for the exceptions and
included license texts.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
