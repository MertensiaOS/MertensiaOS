# Testing MertensiaOS

Run the unit suite from the repository root with the system Python that provides
PyGObject and D-Bus:

```sh
python3 tests/run_tests.py
```

Native password-service tests require `gcc` and `pam-devel` in addition to the
desktop dependencies listed in the README. They compile the real token module
and exercise private PAM services with non-mutating home/keyring stand-ins. They
verify Unicode credentials, requisite failure ordering, missing optional keyring
modules, and rejection of unexpected or repeated password prompts.

The native GNOME Settings redirect test also needs `pkgconf-pkg-config`,
`gtk4-devel` and `libadwaita-devel`. It compiles the actual downstream launcher
and verifies Users routes, unrelated panels, unprivileged execution and launch
errors without opening a desktop window.

Check the packaged token module, Accounts conversation and actual oo7 daemon:

```sh
sudo bash scripts/test-keyring.sh localhost/mertensiaos:base
```

This builds a disposable test overlay with a private D-Bus, home, runtime
directory and dummy passwords. It stores a secret, changes the keyring password
through the real PAM conversation and oo7 module, restarts oo7 and verifies the
new password unlocks the saved secret while the old password is rejected. It has
no host mounts or runtime network access. Only homed is replaced with
`pam_permit` in a private test service; real encrypted-home changes remain
covered by the VM suite below. CI requires both native tests and this oo7
acceptance check.

## Interpreting test results

A test result applies to the source revision, image digest, environment and
options used for that run. Record those details alongside the commands, results
and any skipped coverage. A skipped test is not a pass. Record the result of
each manual check for the image tested.

The unit runner rejects skipped required tests. The ISO harness separately
reports capabilities that need optional fixtures or interactive sessions as
skipped. Required release fixtures make their corresponding checks mandatory;
see [releases](releases.md). Workflow artifacts contain the run's diagnostics;
local `.build/` reports and benchmark logs are ignored developer outputs and are
not available from a fresh checkout. Dated benchmark reports do not certify a
later image.

The [GTK preview instructions](../branding/README.md) exercise layouts without
creating users, changing settings or installing to disks. Unit tests and
previews do not prove that an ISO boots or an installed encrypted system
unlocks. The [Plymouth guide](plymouth.md) covers native renderer previews and
the optional `--graphical-boot` ISO run, which retains production splash
arguments and answers the actual encrypted-root recovery prompt through a
private QMP keyboard.

## Automated ISO integration

`scripts/test-iso.sh` builds and boots the actual `bootc-generic-iso` installer
in QEMU, runs the real installer backend against a newly created 40 GiB qcow2
disk, and boots that installed disk without the ISO. UEFI firmware has Secure
Boot enabled with enrolled keys; a persistent swtpm supplies TPM 2.0 across
reboots. No host block devices or writable host directories are exposed to the
VM.

The integration images layer a fixed test agent onto the production payload and
installer. The agent requires the dedicated QEMU firmware opt-in, virtio channel
and disk serial, and refuses guests with another writable disk. Its commands are
fixed test operations, not a shell. Production Containerfiles never copy this
agent or its service, and production image validation rejects either file. Never
publish an integration image as a production release.

Required host packages are QEMU (`qemu-system-x86_64` and `qemu-img`), swtpm,
enrolled-key OVMF firmware, and Podman for builds. KVM accelerates the run when
available; TCG works more slowly. The default guest RAM allocation is 12 GiB.
The live installer uses the encrypted target disk for bulk image-export scratch
data and checks target capacity for both the deployment and temporary data.
Scratch files are removed before the target is unmounted. Guest RAM is used by
the live desktop and installation processes; adjust it with `--memory-mib`. The
installer requires 3 GiB of installed RAM and recommends 4 GiB. KVM trials on 31
October 2026 passed installation at 3 GiB three times, including installed boot,
TPM/recovery unlock and encrypted-account checks on the latest ISO. 2 GiB and
2.25 GiB ran out of memory during LUKS setup. At 2.5 GiB, installation completed
with only 87–104 MiB available; the latest-ISO run then timed out during
shutdown, without establishing the cause. The check uses kernel `MemTotal`, with
a 512 MiB allowance for firmware/kernel reservations: 2.5 GiB usable is the
blocking threshold and 3.5 GiB usable is the recommendation threshold. The
tested 3 GiB guest exposed 2.74 GiB usable and passes with a recommendation
warning; the tested 2.5 GiB guest exposed 2.31 GiB and is blocked. Swap does not
count toward either threshold. The privileged helper repeats the memory check
before selecting or modifying a disk. Allow substantial free disk space for
images, containers and artifacts. VM artifacts default to `/var/tmp`; choose a
disk-backed `--work-dir` rather than a RAM-backed temporary filesystem for large
ISOs and virtual disks.

```sh
# Read-only capability inventory. Does not build images or start a VM.
scripts/test-iso.sh --check

# Inspect planned container and QEMU commands without writing files.
scripts/test-iso.sh --dry-run --build

# Build isolated test overlays, produce the real ISO, and run all core checks.
sudo scripts/test-iso.sh --build \
  --work-dir /var/tmp/mertensia-iso-run --junit /var/tmp/mertensia-iso-run/junit.xml

# Reuse a production payload already in rootful Podman storage.
sudo scripts/test-iso.sh --build --accel kvm --base-image localhost/mertensiaos:base \
  --work-dir /var/tmp/mertensia-iso-next

# Building an ISO alone requires root; booting a prebuilt integration ISO does not.
sudo scripts/test-iso.sh --build-only --work-dir /var/tmp/mertensia-iso-build
scripts/test-iso.sh --iso /var/tmp/mertensia-iso-build/iso/mertensiaos-integration.iso \
  --work-dir /var/tmp/mertensia-iso-boot --junit /var/tmp/mertensia-iso-boot/junit.xml
```

`--work-dir` must be a new directory. Firmware variables, TPM state, the target
disk, build/QEMU/serial logs and `result.json` remain there for diagnosis. The
harness never deletes or reuses an existing disk. Remove disposable work
directories and the image tags listed in `images.json` after reviewing results.
When launched through `sudo`, the harness gives the invoking user ownership of
the work directory and known diagnostic reports/logs after all VM processes and
report writes finish. Private TPM state retains its original ownership; cleanup
of root-built artifacts may still require `sudo`. `--junit` must be a regular
report file inside the new work directory; report paths cannot traverse symlinks
or target host devices. Recovery keys and account passwords stay in process
memory and are redacted from JSON/JUnit reports; completed test disks contain
only disposable accounts.

Use `--firmware-json /path/to/enrolled-secure-boot.json` to select a QEMU
firmware descriptor explicitly. On systems without a suitable descriptor, pass
both `--ovmf-code /path/to/OVMF_CODE_4M.secboot.fd` and
`--ovmf-vars /path/to/OVMF_VARS_4M.ms.fd`; these explicit overrides are raw
files. A blank variables template will fail the guest's actual Secure Boot
check. `--accel tcg` forces software emulation, while `--accel kvm` requires
accessible `/dev/kvm`. Increase `--boot-timeout` and `--operation-timeout` for
slow hosts. Use explicit `--accel kvm` for a repeat on hosts with KVM access: it
fails early instead of falling back to CPU-intensive software emulation. Auto
mode retains the fallback for hosts without KVM and announces it before a run
starts. The integration-only live ISO uses the serial console with boot messages
enabled. Agent prerequisite failures appear in the virtio handshake and serial
log; timeouts identify the boot stage and the diagnostic files to inspect. The
normal production ISO keeps its regular graphical boot configuration.

The installed-system run also requires the unprivileged headless Brave Origin
probe. It checks effective policies, native namespace/seccomp sandboxing, active
site isolation and HTML rendering. It opens no debugging TCP port. Graphical
desktop integration, two-account browser data persistence and live Safe Browsing
checks remain
[explicit interactive acceptance checks](brave.md#acceptance-checks).

The core run asserts:

1. The real live installer accepts x86_64 UEFI, enabled Secure Boot and TPM 2.0,
   and sees the disposable test disk. The integration ISO uses the production
   osbuild wrapper, which labels the live root filesystem before SquashFS
   compression. The installer image includes a compatibility rule for the
   Fedora® `install_t` transition. The live probe and completed installation
   both require SELinux enforcement, as do the installed-system checks.
1. The actual installation completes its recovery confirmation, removes the
   temporary key and cleans up target mounts/mappings.
1. The installed disk boots with persistent TPM state, root is encrypted,
   automatic TPM unlock succeeds, the saved recovery key independently unlocks
   root, installed SELinux enforces, and GDM is active. Firewalld is active with
   its nftables table loaded and only the DHCPv6 client service in the default
   zone. Greenboot passes before any accounts exist. A later reboot with
   networking disabled must also pass; networking is restored before registry
   tests.
1. The real account helper creates an initial administrator and an additional
   non-administrator with LUKS/ext4 homes. Both authenticate through the actual
   `gdm-password` PAM stack, reject incorrect passwords and appear in
   AccountsService's login cache. The standard user changes their own password
   through the same unprivileged PAM client as the Accounts app. The old
   password must fail and the new one must authenticate through GDM's PAM stack;
   fixture credentials are then restored for subsequent reboot checks. NSS
   `wheel` enumeration must include the homed administrator and exclude the
   non-administrator, covering polkit's administrator identity lookup.
   Enumeration is also checked after restarting AccountsService with at least 64
   shadow entries, including system accounts, to cover the homed user-limit
   regression and GDM's system-account/locked-account filters.
1. Setup retirement disables autologin and revokes the setup caller's access.
   Root unlock, account records and authentication continue working after
   reboot.
1. A second boot uses fresh TPM state so the original sealed token cannot unlock
   root. The harness answers the actual initramfs recovery prompt over a
   test-only serial console, checks that the original token remains unusable and
   the recovered system's accounts work, then restores the original TPM state
   and verifies automatic unlock again.

The fixture invokes the account helper from its trusted root test agent with the
actual caller UID. This tests helper lifecycle and PAM integration; graphical
login sessions and the UI's polkit authorization require the interactive checks
below. Their coverage is explicitly marked skipped in machine-readable reports.

## Signed updates and rollback

Supply `--upgrade-image` with a distinct signed integration payload to exercise
a real `bootc switch --enforce-container-sigpolicy`, reboot into the changed
digest, check root/home authentication, roll back, reboot and verify the
original digest and accounts. Before the successful update, it temporarily
supplies an unrelated public verification key for that exact test repository and
proves signature verification rejects the image without staging a deployment;
original trust is restored even if the check fails. Without that option, the
report marks update/rollback as skipped. Use `--require-upgrade` when CI or
release acceptance requires this coverage.

The update must include the same test agent/service and payload role, be signed,
and be reachable from the guest's QEMU user network. For a separate test
registry repository, embed its public verification key in the disposable
overlay:

```sh
sudo scripts/test-iso.sh --build --require-upgrade \
  --upgrade-image ghcr.io/YOUR_ORG/mertensia-integration:next \
  --upgrade-public-key /path/to/integration-signing.pub \
  --work-dir /var/tmp/mertensia-iso-upgrade
```

The overlay adds a `sigstoreSigned` rule with `matchRepository` for that single
integration repository and enables Sigstore attachment discovery. It preserves
the production default-reject policy and cannot replace existing trust or the
production repository's key. Only a PEM **public** key is accepted. Build and
sign the distinct update overlay separately with
`tests/integration/Containerfile` and `INTEGRATION_ROLE=payload`, using a
different `INTEGRATION_REVISION` value so its deployment digest changes. The
test registry must provide its signature attachments. This harness does not push
or sign images, alter registry access, or insert private signing keys into
guests.

The release workflow uses GitHub Actions OIDC to prepare a signed update fixture
in the separate public `ghcr.io/mertensiaos/mertensiaos-integration` repository.
It requires the complete update and rollback sequence before publishing the
clean production payload. Routine offline ISO runs can omit this sequence and
report it as skipped.

## Exact release candidate upgrade gate

Release CI runs this gate in addition to the signed integration-fixture suite.
The harness installs to a disposable encrypted disk and persists the guarded
test agent on that disk across deployments. It boots the signed baseline digest,
checks the running digest, TPM unlock and Greenboot, and switches to the exact
signed candidate using bootc's policy. It reboots, verifies the candidate digest
and accounts, runs the Brave probe on that deployment, then rolls back and
verifies the original digest again.

```sh
sudo scripts/test-iso.sh --build --base-image localhost/mertensiaos:release \
  --production-upgrade-from ghcr.io/mertensiaos/mertensiaos@sha256:BASELINE_DIGEST \
  --upgrade-image ghcr.io/mertensiaos/mertensiaos@sha256:CANDIDATE_DIGEST \
  --require-upgrade --work-dir /var/tmp/mertensia-release-upgrade
```

Use real verified digest values. To run this gate in GitHub Actions, dispatch
**ISO installation smoke test** with `baseline_image` and `candidate_image`.
This gate reads from GHCR and writes only to the disposable VM. The signed
production images contain no test agent. See
[Brave acceptance checks](brave.md#acceptance-checks) for the probe coverage and
optional desktop checks.

## Automatic updates and Flatpak permissions

Run `scripts/previews/system.py --capture /tmp/system-preview` with the
[GTK preview environment](../branding/README.md#visual-preview) to exercise the
real shared System window with in-memory updates and accounts. Repeat in dark
mode at 640 × 600. `scripts/previews/accounts.py` exercises the existing account
password/create/remove flows inside that window. Unit coverage checks helper
authorization, fixed operations, stale/interrupted state, attempt history,
notification activation and isolated image launchers.

On an installed disposable VM, verify both Settings links and application
shortcuts open the correct view in the same app instance. Click staged-update
and recovery notifications while the window is closed and while Accounts is
open. As an administrator, cancel authentication for download/timer/resume and
confirm the actual setting is restored. As a standard user, confirm update
controls cannot mutate OS state. Close the window during a real download and
verify the systemd service completes and the notifier still delivers. Verify
**Restart…** uses GNOME's normal confirmation and respects session inhibitors.
After recovery, inspect the failure and use **Resume Updates…**; it must not
download, restart or re-enable a disabled timer. These VM checks remain
necessary before release; fixtures and container tests do not establish them.

Run the stock GNOME Software permission checks against a built payload:

```sh
sudo bash scripts/test-flatpak-updates.sh localhost/mertensiaos:base
sudo bash scripts/test-flatpak-updates.sh localhost/mertensiaos:plasma-base
```

The script builds a disposable container with a private Xvfb display, D-Bus and
a local Flatpak repository; it exposes no host mounts. The fixture repository
uses unsigned local test content and a tiny runtime so no SDK is downloaded. It
installs three apps in both system and user scopes, publishes updates with
unchanged, reduced and expanded permissions, and checks the actual GNOME
Software Flatpak plugin's `new-permissions` classification. It verifies
declining an expanded-permission update leaves the installed commit unchanged,
then applies the unrelated updates without installing the held app. CI requires
this check. On Plasma, it reads Discover's Updates page through AT-SPI and
checks that all six entries appear without installing anything. The fixture also
checks that a private system D-Bus cannot activate the DNF daemon. The
container's test files are rejected by production image validation.

These checks do not run the real logged-in user's GNOME background scheduler or
prove the visual review flow. In an ordinary GNOME session, verify Software
starts at login, automatically applies unchanged/reduced-access updates, and
leaves expanded-access updates pending. Open a flagged app's update details and
check that the added access is clearly described. Cancel and verify the old
version remains. Then manually update the app. Stock **Update All** can approve
such updates without forcing the details open; this is the chosen native
behavior. Also verify the update preferences, metered-network deferral, and that
existing Flatpak overrides and portal permissions remain intact.

For actual automatic OS staging, add `--automatic-update-image` to the signed
ISO suite, specifying a tagged healthy fixture in the same integration
repository as `--upgrade-image`. The tag must resolve to the healthy fixture's
signed digest. Release CI creates a unique signed fixture tag and requires this
path. For example:

```sh
sudo scripts/test-iso.sh --build --require-upgrade \
  --upgrade-image ghcr.io/YOUR_ORG/mertensia-integration@sha256:REPLACE_WITH_DIGEST \
  --automatic-update-image ghcr.io/YOUR_ORG/mertensia-integration:healthy \
  --upgrade-public-key /path/to/integration-signing.pub \
  --work-dir /var/tmp/mertensia-automatic-updates
```

The guarded guest operation temporarily points only the disposable booted
deployment's origin at that signed tag, invokes the unmodified production update
service, and restores the origin even on failure. The harness temporarily
remounts the guest's `/sysroot` writable for the two origin writes. It checks
signature policy, the staged digest, desktop status and unchanged boot identity.
The suite then boots the update and verifies accounts and rollback. Recovery
fixtures also verify that staging pauses after both GRUB fallback and Greenboot
rollback, and that administrator acknowledgement does not itself change
deployments. Offline runs without the tagged fixture report automatic staging as
skipped. For the official release fixture, the integration overlay trusts the
same workflow identity as the production payload. Locally signed fixtures can
supply their own public key with `--upgrade-public-key`.

In a normal GNOME session, also verify the OS restart-ready notification, one
delivery per digest/user, stale-notice clearing after boot, and the explanation
of paused OS updates after recovery. These visual checks remain release
acceptance requirements.

## Automatic Greenboot recovery

Build and sign three distinct integration overlays in the same separate
integration repository, using the same public key. Set
`INTEGRATION_HEALTH_MODE=none` for the healthy update, `always` for a persistent
failure and `transient` for a check that fails once per fixture revision. Set a
distinct `INTEGRATION_REVISION` for each image. These hooks invoke the guarded
test agent and must never be included in a production payload.

```sh
sudo scripts/test-iso.sh --build --base-image localhost/mertensiaos:release \
  --upgrade-image ghcr.io/YOUR_ORG/mertensia-integration:healthy \
  --greenboot-failure-image ghcr.io/YOUR_ORG/mertensia-integration:unhealthy \
  --greenboot-transient-image ghcr.io/YOUR_ORG/mertensia-integration:transient \
  --upgrade-public-key /path/to/integration-signing.pub \
  --require-upgrade --require-greenboot-recovery \
  --work-dir /var/tmp/mertensia-greenboot-test
```

`--require-greenboot-recovery` rejects missing fixtures. The release workflow
publishes these disposable signed fixtures, requires this suite, then validates
and publishes only the clean production payload.

The suite checks first-install failure without a rollback deployment, a
transient failure that recovers on the same update, automatic rollback after a
persistent failure, and exhaustion when the fallback is also unhealthy. Fixed
test operations install/remove a local failing check for the first-install and
unhealthy-fallback cases. A stopped guest must report manual intervention;
timeouts, unexpected success and unlimited rebooting fail acceptance.

For pre-userspace fallback, the agent stages the signed healthy fixture, invokes
the upstream rollback-trigger operation and explicitly finalizes the deployment.
It temporarily changes only that deployment's BLS `linux` directive to a
nonexistent test path. GRUB must fall back, and Greenboot must make that
fallback permanent and publish a current-boot recovery event. The test restores
the BLS directive afterward; signed kernel bytes are never changed. This
exercises a GRUB load failure, not a kernel hang or panic.

QEMU exits on each guest reboot. The host starts the next attempt only after a
clean exit, preserving the disk, enrolled firmware variables and TPM identity.
Recovery follows at most eight automatic reboots and never forces a reset of a
running unhealthy guest. Each installed boot has its own numbered QEMU/serial
logs; successful recovery summaries include boot identities and Greenboot
journals. The suite also verifies root/home authentication and recovery-event
metadata after rollback. Missing automatic-recovery coverage is explicitly
reported as skipped on ordinary runs without fixtures.

## Plasma acceptance

The ISO smoke workflow runs GNOME and Plasma in separate jobs. Pull requests and
manual runs also produce a seven-day `mertensiaos-plasma-development` artifact
after the Plasma VM tests pass. The ISO in that archive is built without the
test agent. Its checksum detects corruption. It is unsigned development media
and follows a local image reference.

Repeat the interactive checks below with the Plasma ISO. The installer and setup
screens should use the restricted GNOME Shell session. After setup, sign in
without selecting a session. Verify that Plasma starts, the home unlocks and
**Super+L** shows the password prompt on a plain violet background. Unlock with
the account password. Install a Flatpak through Discover, reboot and launch it.
Check both icons in Mertensia System's OS Updates view using the default Breeze
theme. Test Dolphin, Wi-Fi, audio, suspend, a Flatpak file chooser and a saved
secret after logout. Confirm that Mertensia Accounts opens from the launcher,
**Open Discover** opens the Updates page, Discover flags new Flatpak permissions
and **Restart…** opens Plasma's confirmation dialog. Cancel it once. Verify
update and recovery notifications. Switch to GNOME through GDM and back to
Plasma to test remembered session choices.

## Interactive acceptance

Before releasing, also boot the uninstrumented production ISO in a disposable
UEFI/Secure Boot/TPM VM or test machine and complete the graphical workflow. The
dry-run QEMU plan documents the firmware, TPM and fresh file-disk setup; use a
visible display and the normal production ISO for these checks.

1. Confirm the correct disk is shown, erasure requires explicit confirmation,
   installation progress is legible, and the recovery key can be saved before
   restart. Verify the live installer cannot select mounted/in-use disks.
1. Remove the ISO, boot the installed disk, complete first-boot setup through
   the UI and check regional settings, keyboard input and timezone.
1. Log in through GDM, log out, and log in again. Check the encrypted home is
   usable, the initial account has administrator access, and setup is no longer
   offered. Open Mertensia System → Accounts and check both the account list and
   the signed-in user's profile. Verify name, picture and language changes
   persist after restarting Accounts. From Add User, verify the polkit prompt
   identifies the signed-in administrator and accepts that account's login
   password. Cancel a prompt and check that the form retains its values and
   allows retry. In Settings → System, open Accounts and confirm it launches our
   app rather than GNOME's native Users page. Check Users search results and
   `gnome-control-center system users` (also legacy `users` links) open the same
   app, including while Settings already shows System. Account authorization
   happens in the Accounts view; AccountsService must still reject traditional
   account creation. In Accounts, open your own Password dialog. Check that an
   incorrect current password is rejected, then change the password. Log out,
   reboot, and verify that the new password unlocks the encrypted home and the
   old password fails. If a login keyring is configured, store a disposable
   secret before changing the password and check that it unlocks with the new
   password after reboot, with the secret preserved. A keyring protected by a
   different password may still require that password. If oo7 is unavailable,
   verify Accounts reports the successful login-password change with keyring
   recovery guidance, rather than offering to repeat it.
1. Add a non-administrator, log in as that account, and confirm it cannot create
   administrators. Check both users remain visible after reboot. In Accounts,
   verify the non-administrator can edit their own profile and password but
   cannot add users, change roles, disable sign-in or remove users. As an
   administrator, verify role changes preserve unrelated groups and take effect
   after a fresh sign-in. Confirm the last enabled administrator cannot be
   demoted or disabled, and that the current user cannot be removed or disabled.
   Removal must require the exact username and reject signed-in accounts;
   perform deletion only on disposable test accounts and verify the encrypted
   home is removed. Automatic login remains unavailable for homed.
1. On a disposable disk, test root recovery after changing Secure Boot/TPM
   state, reseal the root volume, and verify automatic unlock on the next boot.
   Test suspend/resume and encrypted-home recovery separately on supported
   hardware.
1. Trigger an automatic rollback with disposable integration fixtures, then log
   into GNOME. Confirm the recovery notification appears with the intended text.
   Log out, log in again and reboot. Confirm that the notification appears once
   per event for each user, including a second user. Confirm normal boots,
   healthy updates and the setup session stay quiet. Temporarily stop the
   session notification service and verify delivery retries when it becomes
   available. The automated suite tests event publication and per-user delivery
   logic, not GNOME visuals.

Record the tested image digest, firmware/TPM versions and pass/fail results.
Automated PAM success does not establish that a full GNOME desktop session
starts correctly. The forced recovery boot tests the real initramfs prompt
through the serial console; verify the production image's graphical recovery
prompt manually.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
