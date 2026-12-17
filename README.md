# MertensiaOS

[![Discord](https://img.shields.io/discord/1546401028751233094)](https://discord.gg/BXJByrmMr)

MertensiaOS is a Linux distribution with a choice of GNOME or KDE Plasma. It
encrypts the system volume, uses a TPM to unlock it and gives each user a
separately encrypted home directory managed by systemd-homed.

MertensiaOS uses the Fedora® 45 bootc base image, modifies selected packages and
adds third-party software. Neither the Fedora Project nor Red Hat provides,
supports or endorses MertensiaOS. The
[Fedora Project](https://fedoraproject.org/) distributes the original Fedora
Linux releases.

Brave Origin is the default browser. MertensiaOS ships the native stable RPM
with enforced site isolation. Browser updates arrive through OS releases and
require a restart. See [Brave Origin](docs/brave.md) for policies, diagnostics
and compatibility checks.

Use Discover on Plasma or Software on GNOME to install Flatpak apps from
Flathub. Both desktops share a background updater that leaves updates requesting
additional permissions pending for manual review. OS updates use bootc: signed
updates download daily on unmetered connections and are staged for your next
restart. A desktop notification tells you when an OS update is ready; automatic
staging never requests a restart. Open **Mertensia System → OS Updates** to
check and download updates, change automatic downloads, or review recovery
pauses. Notifications open this view. See [automatic updates](docs/updates.md)
for controls and permission review.

Greenboot checks local storage and core desktop services after boot and can
automatically restore the previous OS deployment when an update fails. Boots
work offline, and users receive a desktop notification after automatic recovery.
See [boot health](docs/boot-health.md) for checks, limits and diagnosis.

The installer erases a whole disk. Supported targets are x86_64 computers with
UEFI, Secure Boot enabled, a usable TPM 2.0, at least 3 GiB of RAM (4 GiB
recommended), and a disk of at least 24 GiB. The project is under development; a
passing unit suite does not establish that a particular image boots on your
hardware.

See the [documentation index](docs/README.md) for user and developer guides, and
[codebase architecture](docs/architecture.md) for the source layout, image roles
and application boundaries.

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

## Install, update and recover

Follow the [installation guide](docs/installation.md) to install from the ISO,
save the root recovery key outside the live system, then restart and create your
first administrator account. The account password unlocks its encrypted home.
The root recovery key unlocks the system volume.

Open **Mertensia System → Accounts**, or Settings → System → Accounts, to manage
users and create additional encrypted accounts. Settings → System → OS Updates
opens the same app's update view. The `mertensia-accounts` command and older
Accounts links still open Accounts directly. Traditional account creation
through AccountsService is blocked to keep user homes encrypted. Accounts also
lists existing users and provides profile pictures, names, languages and
password changes. Administrators can change account types, disable sign-in and
remove signed-out users. Password changes require the account holder's current
password; administrators cannot reset a forgotten encrypted-home password.
Removal permanently deletes that user's home and files. Password changes also
request an oo7 login-keyring update. If a saved-password keyring stays locked,
it may still need the previous password; Accounts explains when the keyring
service is unavailable.

See [accounts](docs/accounts.md) for account setup and maintenance. See
[recovery](docs/recovery.md) for interrupted installation, root unlock, TPM
resealing and home backups. See [releases and updates](docs/releases.md) for
signing credentials, signature verification, upgrades and rollback.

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
