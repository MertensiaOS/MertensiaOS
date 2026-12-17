# Codebase architecture

The root Containerfile builds the shared MertensiaOS image from a Fedora® bootc
base. GDM handles encrypted-home login and depends on GNOME Shell, which also
runs the restricted installer and first boot. Shell requires Settings (patched
to redirect Users) and the GNOME portal. GNOME Software provides
permission-aware Flatpak updates on both desktops. Plasma hides its launcher and
uses Discover for interaction.

Containerfile.gnome and Containerfile.plasma independently extend that image.
The build checks the common RPM inventory before adding either desktop and
derives the disposable live installer from the selected payload. Application
source, image configuration and developer tooling live in separate directories:

```text
src/mertensia/       Importable Python application packages
  accounts/         Privileged account helper and login-user synchronisation
  firstboot/        Setup/account UI, regional metadata and picker widget
  boot_health/      Offline desktop health checks and GNOME notifications
  updates/          Guarded OS staging and persistent update status
  system/           Shared desktop shell for OS Updates and Accounts
  installer/        Live installer UI, disk checks, deployment and recovery
  ui/               Shared branding paths and GTK theme loading
branding/           Shared stylesheets, tokens, artwork, icons and licensed font
system/
  bin/              Installed desktop launchers and shell utilities
  config/           Installed desktop configuration, grouped by consumer
  patches/          Downstream changes to upstream packages
installer/
  bin/              Live installer launchers
  config/           Live session, authorisation and ISO configuration
scripts/            Build, release, source validation and VM entry points
  previews/         Safe GTK previews using sample data
tests/             Test runner and test suites
  unit/             Application, configuration, packaging and script checks
  integration/      Disposable QEMU harness, guest agent and image overlays
docs/               Build, test, release, recovery and architecture guides
```

`output/` contains generated disks and ISOs. `.build/` is local build state.
Both are ignored by Git and excluded from the Podman context along with caches
and private signing material in `.containerignore`.

## Images and installed files

The root `Containerfile` builds the production-capable desktop payload. It
installs accounts, firstboot and shared UI modules under
`/usr/lib/mertensia/python/mertensia/`, and branding under
`/usr/share/mertensia/branding`. Configuration source directories follow their
consumers (`systemd`, `polkit`, `gdm`, `homed`, `containers`, `desktop`,
`gnome`, `sysusers.d`, `tmpfiles.d`, `identity` and `accountsservice`). The
Containerfile maps these files to the paths required by each system component.

Both builds run `scripts/clean-desktop.py` after RPM installation. It removes
the SSH server, domain authentication, cloud helpers, foreign-architecture
emulators, NFS server, GNOME Tour, unused Software plugins and the Passim LAN
cache daemon. The Fedora package `passim-libs` remains for fwupd. RPM checks the
exact removal set before DNF runs; dependency cascades fail the build.
`scripts/check-desktop-policy.py` verifies package retention and activation
paths.

GNOME Software's required DNF daemon RPMs remain, but its service is masked,
D-Bus activation is removed and Polkit actions are denied. Fedora Flatpak remote
setup and rpm-ostree Count Me are masked. SSH clients, NFS clients, Avahi
desktop discovery, the full Noto collection and language packs remain. Cleanup
restores `nfs-client.target` after NFS server erasure disables it; rpcbind stays
available on demand without boot enablement.

Firewalld starts at boot and uses nftables. Network connections without an
explicit zone use `mertensia-public`, which allows DHCPv6 client traffic and
keeps inbound services such as mDNS and remote desktop closed by default.
Administrators can select a different zone per NetworkManager connection for
trusted networks. Bootc preserves local `/etc` overrides on upgrades.

Flatpak's signed Flathub remote lives in `system/config/flatpak/` and is shipped
under `/usr/share/flatpak/`. GNOME Software checks permissions and runs
background updates in ordinary GNOME and Plasma sessions, excluding setup and
the live installer. Plasma uses Discover for browsing, installing and manually
updating Flatpaks. Its notifier and firmware backend are excluded. Neither store
manages host packages. GSettings defaults enable updates and notifications while
retaining user preferences. Installed Flatpaks live in persistent
`/var/lib/flatpak` or encrypted user homes.

The native Brave Origin stable RPM is installed from its signed upstream
repository during the payload build and follows bootc OS updates. Browser
policies live under `system/config/brave/`. GNOME MIME defaults select the
upstream desktop entry and respect per-user preferences. See
[Brave Origin](brave.md) for policies and validation.

`mertensia.updates` is a small guard around `bootc upgrade`, invoked by the
packaged bootc timer/service with image-owned drop-ins. It defers staging until
boot health and recovery collection succeed, respects metered connections and
pinned images, and never requests a reboot. The existing recovery event ID and
an administrator acknowledgement prevent update/recovery loops. Public status
and private acknowledgement live under `/var/lib/mertensia/updates/`; the status
service refreshes the public record after boot and on bootc's
`bootc-status-updated.target`, including manual deployment changes. The staging
helper publishes activity before downloading and refreshes it after each
attempt. Separate attempt history retains timestamps and deferral/failure
reasons when the status publisher reads bootc. `mertensia.updates.client`
combines this record with read-only systemd properties; the GTK update view
polls in worker threads. Its fixed-operation pkexec helper independently
validates the caller's wheel membership and installed-system status, then starts
the existing staging service, controls its timer, or acknowledges recovery under
the update lock. It cannot select image references, bypass staging guards, run
arbitrary units or reboot. The desktop notifier handles restart notices and
opens OS Updates on activation. See the [update reference](update-reference.md)
for interfaces and policy.

`mertensia.boot_health` implements the offline desktop checks used by Greenboot
and the per-user GNOME recovery notifier. Greenboot owns retries and bootc
rollback; MertensiaOS's separate status collector publishes confirmed recovery
metadata under `/var/lib/mertensia/boot-health/`. The notifier reads that
metadata without root privileges and stores delivery state inside the encrypted
user home. Greenboot is pulled in by `graphical.target`; its probe waits for
local services without ordering itself after a possibly stuck service start job.
The live installer and direct development VM overlay mask recovery. See
[boot health](boot-health.md) for the policy and interfaces.

`Containerfile.installer` derives from that payload, adds only the live
installer package and launchers, and overrides live-session configuration. It
inherits shared branding from the payload. Installer code is absent from the
clean payload. The disposable installer and first-boot accounts disable screen
locking before GNOME Shell starts. The live image disables sleep; first boot
instead holds a sleep and lid-switch inhibitor limited to the setup session,
released when that session ends. Normal user sessions retain their lock and
sleep settings. Both setup windows intercept close requests: active work cannot
be closed, and idle windows offer return, restart or shutdown instead of leaving
an empty desktop. `Containerfile.dev` adds the disposable testing account for
direct VM images. The integration Containerfile adds a test-only agent and
service to disposable payload/live overlays; release validation rejects these
artifacts in production.

Executable Python launchers remain at the paths referenced by desktop entries,
polkit and systemd. They use Python isolated mode (`-I`) and prepend only the
absolute, image-owned module directory. Working-directory modules and
`PYTHONPATH` cannot override privileged helper imports. Source previews and the
test runner explicitly add the checkout's `src/` directory; application packages
do not modify the import path themselves.

## Application boundaries

GNOME Settings delegates local user management to Mertensia System's Accounts
view. The System page has external Accounts and OS Updates launchers; its
Application Updates row still opens GNOME Software. Search results for Users and
direct panel links open Accounts. The native GNOME Users page is not registered.
GNOME Online Accounts remains a separate cloud-service settings panel.
AccountsService remains installed for user enumeration, profiles and GDM.

The desktop app is `mertensia.system.ui`, launched by
`/usr/bin/mertensia-system`. An Adw.ViewStack switches between the reusable
`mertensia.accounts.ui.AccountsView` and `mertensia.updates.ui.UpdatesView`.
Page arguments use one Gio.Application instance, including when another launcher
or notification opens it. The older `/usr/bin/mertensia-accounts` launcher and
`--add-user` compatibility option on `mertensia-firstboot` open Accounts and its
creation form; first-boot setup retains its separate lifecycle. GTK runs
unprivileged, with blocking IPC in worker threads. The client lists home1
records and login1 sessions, uses AccountsService's homed-aware profile/avatar
methods, and changes its own password through the dedicated `mertensia-password`
PAM service. The unprivileged client verifies the current password through home1
before starting PAM. `pam_mertensia_password` collects and caches both old and
new PAM tokens; requisite `pam_systemd_home` updates the encrypted home, then
optional `pam_oo7` requests login-keyring re-encryption. There is no
shadow-account fallback, and a homed failure stops before oo7. The token module
has no authentication authority: homed validates the credentials. Passwords
travel in PAM conversations, D-Bus messages or helper stdin, never argv.

PAM is not transactional, and oo7's optional hook does not acknowledge completed
re-encryption to the client. An unavailable listener produces a post-change
warning; a separately protected keyring may still require its previous password.
If PAM reports an error, the client checks whether the new home password already
works and reports a committed change separately from failure or an unknown
result. It never automatically rolls back or repeats a password change. Native
PAM tests verify token handling and failure ordering; the private oo7 acceptance
test checks saved-secret preservation and old/new password behavior after daemon
restarts.

Administrative account creation, role changes, sign-in disabling and removal use
the existing pkexec helper. It validates the original caller, setup state,
target and operation under the lifecycle lock. It protects the last enabled
administrator, prevents disabling or removing the caller, and refuses removal of
an in-use home. Role changes preserve unrelated group memberships. Signed
offline homed updates reconcile with the encrypted home on the next login; group
changes require a fresh session. The app does not enable automatic login for
encrypted homes or offer administrator password resets for other users.

The GTK UIs launch their respective privileged helpers through `pkexec`. UI code
does not import privileged helper modules. Helpers validate requests and system
state independently of client-side validation.

The account helper's `backend.py` identifies the caller and controls account
lifecycle transitions. `validation.py` checks untrusted requests, `state.py`
provides durable writes and the exclusive lifecycle lock, and `operations.py`
implements D-Bus and system command operations. Firstboot and the Accounts
manager share account validation; regional metadata stays in GTK-free
`regions.py`, while the search dialog lives in `picker.py`.

The installer helper's `backend.py` orchestrates installation and its CLI.
`devices.py` handles hardware discovery, selected-disk identity and busy-device
checks; `deployment.py` handles image configuration and installed-system setup;
`recovery.py` owns private retained state, locking, resume and discard
operations, and encryption key confirmation. `commands.py` owns subprocess
errors and JSON events; `constants.py` holds installer paths and policy
constants.

The confirmation screen snapshots the selected disk. The helper's `install`
command requires that snapshot as JSON in `--expected-disk`, alongside `--disk`.
It compares the path, stable path, size, serial and kernel disk sequence before
proceeding, and rechecks the attachment sequence immediately before erasure. A
missing sequence or changed identity stops installation; even disks without
serial numbers cannot silently replace the confirmed disk at the same path.

The installed system uses a LUKS root volume with TPM unlock bound to Secure
Boot PCR 7 and a separate root recovery key. systemd-homed manages encrypted
user homes, which unlock with their account passwords.

Installer helpers emit newline-delimited JSON events. Installation retains its
temporary LUKS key until the UI sends `confirm-recovery` on stdin and unlock/key
removal checks succeed. New installations format the encrypted ext4 root with
the fs-verity feature enabled. A sealed composefs deployment uses that feature
to verify filesystem objects against the digest in its signed UKI. The account
helper accepts one JSON request on stdin and returns a JSON result; caller
identity and persisted lifecycle state determine which operation is permitted.
Secrets must stay out of argv and diagnostics.

## Working on the repository

Follow the [contribution guide](../CONTRIBUTING.md), including
[Conventional Commit subjects and PR titles](../CONTRIBUTING.md#commit-messages-and-pr-titles).

Run `python3 scripts/check-source.py` and `python3 tests/run_tests.py` from the
repository root. The runner discovers both `tests/unit/` and the host-side
integration harness checks and fails if required tests are skipped. For a
focused suite from the repository root:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests/unit -p 'test_accounts_backend.py'
```

Packaging tests stage the Containerfile COPY inputs into a temporary image tree,
exercise relocated launchers with an untrusted working directory and PYTHONPATH,
and verify required configuration destinations. They do not install the OS or
replace the [VM and interactive acceptance tests](testing.md).

When adding an application module, keep its package included by the appropriate
Containerfile. Put executable entry points in the relevant `bin/`, shared
artwork in `branding/`, and configuration beside its system consumer. Update
Containerfile inputs, tests and documentation together. ISO CI watches source,
branding, configuration, scripts, tests and build-context rules.

For visual checks, use the safe [preview tools](../branding/README.md). For
build and release commands, see [building](building.md) and
[releases](releases.md). Keep test overlays separate from releasable images.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
