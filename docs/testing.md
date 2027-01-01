# Testing MertensiaOS

Install the [test dependencies](../README.md#run-checks) and run
`python3 tests/run_tests.py` from the repository root. This includes native PAM
and GNOME Settings tests. Use
[GTK previews](../branding/README.md#visual-preview) to check layouts with
sample data.

Test the packaged password service against a built payload.

```sh
sudo bash scripts/test-keyring.sh localhost/mertensiaos:base
```

This isolated test checks that oo7 preserves a saved secret across a password
change and daemon restart. The VM suite tests encrypted homes.

## Interpreting test results

Record the revision, image digest, firmware, TPM, commands, results and skips.
The unit runner fails on skipped tests. The VM harness reports missing optional
fixtures as skipped. [Release builds](releases.md) require signed upgrades,
rollback and automatic recovery. Verify graphical login and authorization
[interactively](#interactive-acceptance).

## Automated ISO integration

Install QEMU (`qemu-system-x86_64` and `qemu-img`), swtpm, OVMF with enrolled
Secure Boot keys and Podman. Use a new disk-backed work directory with room for
the ISO, images and a 40 GiB virtual disk. The guest defaults to 12 GiB RAM.
Adjust with `--memory-mib` and follow the
[installer requirements](installation.md).

The harness boots the integration ISO, installs to a disposable disk and boots
that disk without the ISO. **Never publish the test overlays.** They include a
guest agent that production validation rejects.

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

Inspect `result.json`, the serial and QEMU logs, and any JUnit report in
`--work-dir`. Keep `--junit` inside that directory. Remove the disposable
directory and image tags in `images.json` after review. Private TPM state may
require root to remove.

### VM options

- Use `--accel kvm` to require hardware acceleration or `--accel tcg` for
  emulation. On slow hosts, increase `--boot-timeout` and `--operation-timeout`.

- Select enrolled firmware with `--firmware-json` or supply both `--ovmf-code`
  and `--ovmf-vars` as raw files. Blank variables fail Secure Boot.

- The default run uses serial output. Run the
  [graphical boot test](plymouth.md#graphical-vm-acceptance) separately for the
  splash and encrypted-root prompt.

- If a slow VM shows a sign-in screen before installation or initial setup, wait
  for the window to appear or send **Ctrl+Alt+F2** to the guest.

### What the core run checks

- The live installer starts GDM and D-Bus before installation.
- UEFI, Secure Boot, TPM 2.0, enforcing SELinux, disk selection, recovery key
  confirmation and removal of the temporary key.
- Encrypted root, automatic and recovery-key unlock, GDM, firewall defaults,
  Greenboot and offline reboot. A fresh TPM forces the recovery prompt.
- Administrator and standard accounts, encrypted homes, GDM password checks,
  password changes, AccountsService visibility, group membership and retirement
  of the setup account.
- [Brave policies, rendering and sandboxing](brave.md#acceptance-checks).

The password-change test uses a separate disposable account. After checking its
initial password through GDM PAM, the agent waits for systemd-homed to finish
unmounting the home. It submits one change through the desktop client and
verifies that the old password fails and the new one works. A timeout stops the
test before the change. The agent never retries a password change.

After rotation, the agent checks that a standard user cannot grant administrator
rights, the last administrator cannot be demoted and the caller cannot disable
their own account. It promotes and demotes the disposable account, checks that
an unrelated group survives, locks and unlocks the home, then verifies that only
an exact username confirmation removes the encrypted home image. These checks
exercise the installed helper with a simulated caller identity. Test the
graphical Polkit prompt separately.

## Sealed boot integration

Use a dedicated build VM with the
[sealed build tools](building.md#build-a-sealed-development-payload),
`virt-fw-vars` and raw OVMF variables containing Microsoft Secure Boot keys.
Generate disposable keys outside the checkout. Never give the test harness
release keys. The instrumented guest includes a privileged test agent.

```sh
keys=$(mktemp -d)
openssl req -new -x509 -newkey rsa:3072 -nodes -days 7 -subj /CN=MertensiaTest \
  -keyout "$keys/mok.key" -out "$keys/mok.pem"
openssl genrsa -out "$keys/pcr.key" 3072
sudo -n bash scripts/test-iso.sh --build --sealed "$keys" --accel kvm
```

The harness adds its test agent before sealing the payload. It enrolls the test
certificate in a private OVMF variable store and gives the initial boot entry
three attempts. It confirms that the first boot requires recovery and that the
health service clears the counter after desktop checks. A fresh sealed run
without upgrade or first-install failure fixtures submits an incorrect recovery
key through the account helper, checks that setup remains open, and retries with
the correct key. Upgrade and first-install failure fixtures use the standalone
enrollment command. Both paths check the signed PCR policy. On subsequent boots
the agent can connect before systemd measures the signed `ready` phase into PCR
11\. The harness waits for desktop health before testing the TPM token in
userspace. The initial unlock must still succeed without a passphrase on normal
boots.

On a cold boot after rollback, reading the deployment metadata can take several
seconds. The sealed health service allows up to 20 seconds for the initial
`bootc status --json` query. A timeout fails the check before the service can
confirm the trial or change the recorded healthy deployment. Other desktop
probes retain their five-second command limit and shared deadline. The guest
allows 270 seconds for sealed boot health, including 30 seconds beyond the
service timeout for startup and polling.

The harness repeats recovery and enrollment with a replacement TPM. For an
update test use a distinct sealed fixture signed by the same disposable keys.
The pre-enrolled certificate leaves the interactive MokManager flow untested.

## Signed updates and rollback

Build a distinct signed test image with `tests/integration/Containerfile`,
`INTEGRATION_ROLE=payload` and a new `INTEGRATION_REVISION`. Use a separate
registry repository reachable from the guest and publish signature attachments.
Pass only the **public** PEM key. The overlay scopes trust to that repository.

```sh
sudo scripts/test-iso.sh --build --require-upgrade \
  --upgrade-image ghcr.io/YOUR_ORG/mertensia-integration:next \
  --upgrade-public-key /path/to/integration-signing.pub \
  --work-dir /var/tmp/mertensia-iso-upgrade
```

The harness checks that an unrelated key fails before staging. It then upgrades,
reboots, verifies the digest and accounts, rolls back and checks the original
deployment. Use `--require-upgrade` to fail if coverage is missing.

### Sealed update fixtures

Use `--sealed` with `--upgrade-image` pinned by digest and
`--automatic-update-image` set to the signed integration tag. Switching to the
already installed tag is a no-op. The wrong-signer probe checks both the
explicit switch and the automatic download command. Use the same repository,
boot certificate and PCR key for the installed and candidate images. Each new
image needs a distinct composefs root and a higher
`io.github.mertensiaos.release-order` value such as `2.1`. Apply labels and test
instrumentation before sealing. Keep the agent and the scoped test registry
policy in each payload.

To repeat an exact sealed automatic update test, replace `--build` with
`--iso /path/to/mertensiaos-integration.iso` and choose a new work directory.
Use the same instrumented ISO, `--sealed-payload`, `--sealed` certificate,
`--graphical-boot`, `--target-image`, update references and
`--upgrade-public-key`. The live agent configures trust on the disposable
installed disk. The ISO already contains the payload and target, so changing
either requires rebuilding the media. Tests that embed the key in a payload
overlay still require `--build` to set that key.

The sealed harness installs the registry target directly, checks for a
three-attempt staged entry and compares the next boot's digest with the service
result. For a persistent failure use `--greenboot-failure-image` with a
separately signed sealed fixture that masks GDM. The sealed health runner checks
GDM directly. GRUB kernel corruption and transient Greenboot scripts are
specific to OSTree.

The test agent also checks the kernel journal for interrupted fs-verity
descriptor reads. For an interrupted lookup it remeasures the named object,
compares the SHA-512 fs-verity measurement with its composefs address and reads
the whole file. A mismatched measurement, read error or unexplained lookup
failure fails the test.

## Exact release candidate upgrade gate

The release workflow uses `scripts/test-sealed-release.sh` to install a signed
sealed payload in KVM. It adds the test agent to the disposable machine's
writable configuration, keeping the signed root and UKI intact. The first run
tests installation and TPM replacement. Later runs also test wrong-signer
rejection, automatic staging, the exact booted digest and rollback to the
previous release.

To retest two published GNOME versions, dispatch **ISO installation smoke
test**. Supply `baseline_image` and `candidate_image` as distinct full
`ghcr.io/mertensiaos/mertensiaos@sha256:…` references. This manual check uses
the public certificate from the verified candidate, the production UKIs and a
disposable TPM. It exercises direct signed switches and rollback. The Plasma leg
still checks development media.

## Automatic updates and Flatpak permissions

Run the permission checks against each built payload.

```sh
sudo bash scripts/test-flatpak-updates.sh localhost/mertensiaos:base
sudo bash scripts/test-flatpak-updates.sh localhost/mertensiaos:plasma-base
```

The container checks system and user Flatpaks, permission changes, declining an
update and Discover's update list on Plasma. A separate unprivileged container
runs the installed OS notifier against a test notification service on a private
session bus. It checks retry after a rejected delivery, suppression of restart
notices during recovery, duplicate notifications and the **Open OS Updates**
action sent to the service. Check the appearance and click behavior in a real
desktop session.

In a logged-in session, check that Software applies unchanged or reduced
permissions and leaves expanded access pending. Review the added permissions,
cancel, then update manually. Check metered deferral, preferences and existing
overrides. **Update All** can approve new access.

For OS staging, point `--automatic-update-image` at a tag resolving to the same
signed healthy digest as `--upgrade-image` in the integration repository.

```sh
sudo scripts/test-iso.sh --build --require-upgrade \
  --upgrade-image ghcr.io/YOUR_ORG/mertensia-integration@sha256:REPLACE_WITH_DIGEST \
  --automatic-update-image ghcr.io/YOUR_ORG/mertensia-integration:healthy \
  --upgrade-public-key /path/to/integration-signing.pub \
  --work-dir /var/tmp/mertensia-automatic-updates
```

The VM checks the production staging service, signature, staged digest, desktop
status, reboot and rollback. Without the tagged fixture it skips automatic
staging.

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

The suite requires bounded retries when no healthy deployment exists, recovery
on the same deployment after a transient failure and automatic rollback after
persistent failure. It also tests GRUB fallback with a missing kernel path.
Inspect the numbered boot logs, Greenboot journals and recovery event in the
work directory. Confirm staging pauses after fallback and that acknowledgement
alone leaves deployments unchanged.

## Plasma acceptance

Use the Plasma ISO for the interactive checks below. The development artifact
from the smoke workflow is unsigned. Use production media for release checks.

- Setup runs in the restricted GNOME session. After setup, Plasma should start
  by default. Check session selection in GDM, screen lock, suspend, Wi-Fi,
  audio, Dolphin, file choosers and saved secrets after logout.
- On the first Plasma login, check `systemctl --user is-active oo7-daemon`
  before opening any application that uses saved passwords. Store a test secret
  and check retrieval after changing the password and rebooting.
- Install an app through Discover and launch it after reboot. Check permission
  warnings, the **Open Discover** shortcut, update and recovery notifications,
  Breeze icons and Plasma restart confirmation. Test cancellation.

## Interactive acceptance

Boot the uninstrumented production ISO on disposable hardware or a VM with UEFI,
Secure Boot and TPM 2.0. Record each result for the tested digest.

### Installation and recovery

- Check disk identity, in-use disk rejection, explicit erase confirmation,
  progress and saving the recovery key. Remove the ISO and finish setup. Check
  regional settings, keyboard and time zone.
- On a sealed install, verify that **Unlock automatically with the TPM** starts
  on. Correct a mistyped key, finish setup and cold boot without a key prompt.
  On a separate fresh installation, turn the switch off, check that the field
  clears and confirm that the next boot requests the recovery key.
- Test the [graphical recovery prompt](plymouth.md#graphical-vm-acceptance)
  after changing TPM or Secure Boot state. Reseal root and verify automatic
  unlock. Check suspend, resume and home recovery on supported hardware.

### Accounts

- Sign in twice through GDM. Verify home access, administrator rights and setup
  retirement. Check that profile edits survive restarting Accounts.
- With SELinux enforcing, test a homed account with no avatar and another with
  an avatar. Change the session in GDM where a choice is available. Verify that
  AccountsService stays running, the next login remembers the session and the
  avatar is unchanged. Check the journal for cache access denials.
- Check Settings links, Users search and `gnome-control-center system users`.
  AccountsService must reject traditional user creation. Verify the Polkit
  prompt identifies the administrator and allows cancellation and retry.
- Check `systemctl is-active polkit-agent-helper.socket` and authenticate an
  Accounts operation. Verify `sudo -k id -u` prints `0` for an administrator. As
  a standard user, open a file outside the sandbox through a Flatpak file
  chooser to test the document portal.
- Store a disposable keyring secret. Try an incorrect current password, then
  change the password and reboot. Verify the new password unlocks the home, the
  old one fails and the secret survives. Check recovery guidance when oo7 is
  unavailable or the keyring has a separate password.
- Add a standard user. Verify both users appear after reboot. The standard user
  can edit their own profile and password but cannot administer users. Role
  changes must preserve other groups and apply after fresh login.
- Check last-administrator and current-user safeguards. Removal must reject
  signed-in accounts and require the exact username. Delete only disposable
  accounts and verify home removal. Automatic login must stay unavailable.
- After a role or sign-in change, compare the profile immediately with
  `homectl inspect USER` before pressing Refresh. Test both directions.

### Concurrent encrypted homes

Use a disposable VM. Switching users exhausted the root filesystem on a 48 GiB
ext4 test disk even though both accounts could sign in separately. Run this
check with the default home settings. A successful sequential login test does
not cover simultaneous allocation.

1. Create both accounts before signing in. From a separate guest console, record
   `df -h /`, `du -h /var/home/*.home` and `ls -lh /var/home/*.home`. Compare
   allocated space with the apparent sizes.
1. Sign in as the standard user. Choose **Switch User** and sign in as the
   administrator without ending the first session. Repeat the measurements.
   Confirm both sessions exist with `loginctl list-sessions` and check that the
   first session is locked.
1. If sign-in fails, inspect `journalctl -b -u systemd-homed` for allocation
   errors. Record free space again before ending either session.
1. Sign out both users. Once `homectl list` shows inactive homes, verify their
   reserved sizes still match the baseline. Treat disk exhaustion or failure to
   activate the second home as a failed test.

The installed guest's initial account checks also activate both homes through
home1 and verify that the images stay allocated and the system retains free
space. They leave desktop switching and screen locking to the graphical test.

On a disposable account, verify **System → Accounts → Encrypted storage**
reports the reservation. Expand an active home as an administrator. Check the
size again after logout and login. Bring the home below its low-space threshold
and wait for `mertensia-home-storage.timer`. Check that the home grows, a
sentinel file survives and the other image stays unchanged. With the system at
its [storage reserve](architecture.md#encrypted-home-storage), check that
creation and manual expansion fail cleanly and the timer leaves both images
unchanged. Release the test allocation and verify growth resumes.

Repeat with a disposable upgrade from the previous sparse home defaults. With
two homes whose apparent sizes together exceed available storage, sign in to one
account and check for a low-space warning. Sign out before switching users and
verify that the update has neither resized the images nor enabled managed growth
for them. On a managed home, simulate a failure after image allocation and
verify that repeated timer runs do not reserve another increment while the
filesystem size remains unchanged.

### Updates and notifications

- Open both System views through Settings, launchers and notifications. Check
  single-window navigation, cancellation of administrator prompts and denial of
  standard-user changes. Close the app during a download and verify completion.
  Check restart confirmation and session inhibitors.
- Check one restart notice per user and digest, cleared after reboot. Trigger
  automatic rollback with disposable fixtures. Check one recovery notice per
  event per user across logins and reboots, retry after notification service
  interruption and silence during setup and healthy boots.
- After investigating recovery, **Resume Updates…** must clear the pause without
  downloading, restarting or enabling a disabled timer.
