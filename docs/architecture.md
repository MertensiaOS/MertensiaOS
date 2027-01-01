# Codebase architecture

MertensiaOS builds GNOME and Plasma desktops from a shared Fedora® bootc image.
Both use GDM for encrypted-home login, GNOME Shell for setup and GNOME Software
for background Flatpak updates. Plasma uses Discover as its storefront.

## Images and installed files

The root `Containerfile` builds the shared image. `Containerfile.gnome` and
`Containerfile.plasma` check its RPM inventory and add the selected desktop.
`Containerfile.installer` extends that payload with the disposable live session.
Only development and integration overlays may add test users or guest agents.

| Source                                | Installed role                                                                                           |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| `src/mertensia/`                      | Python packages under `/usr/lib/mertensia/python/mertensia/`. Only the live image includes `installer/`. |
| `branding/`                           | Themes, icons, fonts and artwork under `/usr/share/mertensia/branding/`                                  |
| `system/bin/`, `system/config/`       | Payload launchers and configuration grouped by consumer                                                  |
| `installer/bin/`, `installer/config/` | Live launchers, session configuration and ISO settings                                                   |
| `system/patches/`                     | Changes applied when rebuilding upstream packages                                                        |

Edit file destinations in `scripts/payload-files.json` or
`scripts/installer-files.json`. See [building](building.md) for stage order,
downstream patches, cache behavior and production inputs.

After RPM installation, `scripts/clean-desktop.py` removes unused services and
checks for dependency cascades. `scripts/check-desktop-policy.py` verifies the
remaining packages and activation paths. Desktop stores manage Flatpaks. The DNF
daemon stays disabled even when another package requires its RPMs.

### Setuid programs

Both desktops and the live installer retain setuid root on three programs.
`sudo` supports terminal administration and recovery, `pkexec` runs authorized
helpers, and `fusermount3` supports user mounts such as the Flatpak document
portal. Polkit uses `polkit-agent-helper.socket` to start its PAM helper under
systemd. The `mertensia-homed-pam` SELinux module allows the helper and `passwd`
to exchange D-Bus messages with `systemd-homed` for authentication and password
changes. It also lets the helper hold the write end of the home reference pipe
that homed passes to PAM.

Keep the desktop Polkit agent running for graphical authorization. With socket
activation, the helper sees the effective UID of `pkexec` (root) when its
built-in text agent connects. The authorization belongs to the invoking user, so
Polkit can report
[`No session for cookie`](https://github.com/polkit-org/polkit/issues/686). Use
`sudo` for terminal administration. In a shell without an agent, run a separate
[`pkttyagent --process $$`](https://polkit.pages.freedesktop.org/polkit/pkttyagent.1.html)
in the background as the invoking user. Wait for registration before running
`pkexec --disable-internal-agent` from that shell and stop the agent when done.

The build clears the setuid bit on reviewed RPM files, including Brave's
fallback sandbox. Brave requires user namespaces. Use Accounts for encrypted
home changes. Direct `su`, traditional shadow password updates and
user-initiated privileged mounts through `mount` or `mount.nfs` no longer
elevate privileges. Root services and desktop mounts through UDisks can still
manage filesystems.

The image checks reject unexpected setuid files, missing exceptions and changes
to their ownership or permissions. Review new paths in
`scripts/clean-desktop.py` and `scripts/check-desktop-policy.py` when refreshing
RPMs. Restoring RPM permissions wholesale would undo this policy.

### Networking

Firewalld starts at boot and uses nftables. Network connections without an
explicit zone use `mertensia-public`, which allows DHCPv6 client traffic and
keeps inbound services such as mDNS and remote desktop closed by default.
Administrators can select a different zone per NetworkManager connection for
trusted networks. Bootc preserves local `/etc` overrides on upgrades.

For desktop behavior and policy, see [apps and updates](updates.md),
[Brave Origin](brave.md), [OS staging and authorization](update-reference.md)
and [Greenboot recovery](boot-health.md).

## Application boundaries

GTK runs unprivileged and moves blocking calls to worker threads. Each `pkexec`
helper independently checks the caller, request and current system state. Keep
secrets out of command arguments and diagnostics.

Installed Python launchers use isolated mode (`-I`) and load modules only from
the image-owned application directory and system paths. Tests and previews load
the checkout's `src/` directory explicitly.

### Accounts and first boot

`mertensia.system.ui` hosts Accounts and OS Updates in one application. GNOME
Settings, `mertensia-accounts` and `mertensia-firstboot --add-user` route to it.
Only initial device and administrator setup use `mertensia.firstboot.ui`. Both
forms share `accounts.validation`.

The Accounts client uses home1 for encrypted homes, login1 for sessions and
AccountsService for profiles. The `mertensia-password` PAM service passes the
old and new passwords to homed. Only after homed succeeds can oo7 update the
login keyring. These changes are independent. On error, the client checks
whether the new password already works before reporting the outcome. Never retry
or roll back a password change automatically.

AccountsService saves session preferences in the homed user record. It also
passes existing profile files, including the avatar, back to homed during an
update. The `mertensia-accounts-homed` SELinux module lets AccountsService
traverse the systemd cache and read the homed profile cache. It lets homed read
the returned file descriptors. The module grants no cache writes.

The account helper checks the caller, target and setup state under the lifecycle
lock. It protects the last enabled administrator, prevents disabling or removing
the caller and refuses removal of an active home. The helper and Accounts
resolve group membership and lock status using matching homed entries for the
local machine ID and hostname. Matching entries add group memberships, and the
last matching lock setting wins. The helper refuses global changes to a field
controlled by a local rule.

In `accounts/`, `backend.py` controls lifecycle transitions, `state.py` owns
locking and durable writes, and `operations.py` handles D-Bus and system
commands. The helper reads one JSON request on stdin and returns a JSON result.

### Encrypted home storage

New accounts use preallocated LUKS images with ext4 under `/var/home`. Disabling
homed's automatic resize and rebalancing prevents sign-in from growing an image.
Disabling online and offline discard keeps its blocks reserved across logout.
Deleting files frees space inside the home. Removing the account returns its
reservation to the system.

Under the account lifecycle lock, `accounts/capacity.py` starts with space
available to ordinary users. It subtracts unallocated portions of existing home
images, one eighth of filesystem capacity for the OS (at least 4 GiB and at most
32 GiB), and 256 MiB for metadata and rounding. This limits home allocations.
Logins happen outside this lock, so the helper checks image allocations twice,
rejects a changing snapshot and uses the lower free-space reading. Other system
writes can still consume that space.

New homes take a quarter of the remaining budget, rounded down to 256 MiB
increments and bounded between 2 and 16 GiB. Creation fails if 2 GiB cannot fit.
Once a minute, `mertensia-home-storage.timer` checks active managed homes. Below
20% free or 4 GiB free, whichever threshold is smaller, homed grows the mounted
filesystem by roughly a quarter of the image size (1 to 8 GiB, limited to the
remaining budget). Administrators can request one such expansion in **System →
Accounts** before a large transfer. A write can fill the home between checks.
Free space or expand the home before retrying.

The account helper marks new homes with `mertensiaManagedHome` in their homed
records. Both expansion paths check that marker and reject conflicting storage
settings, image paths or mount points in the record, per-machine overrides and
local bindings. If one home fails its check, the timer service reports the
failure and continues checking the other active homes.

Before asking homed to expand an image, the helper writes its inode, target size
and original filesystem capacity to `/var/lib/mertensia/home-resizes/USERNAME`.
It reserves any outstanding bytes and blocks further increments until both the
target image size and filesystem growth are observed. A timeout can leave a
resize in progress. If the check continues to fail, back up the account and
inspect the homed journal, image size and mounted filesystem before attempting
recovery.

At desktop login, the notifier warns when existing sparse home allocations would
consume the system reserve. It does not intercept PAM or prevent login. Existing
homes keep their settings and sizes. The service never shrinks a home or unlocks
one to resize it. Older sparse images may already promise more space than the
disk holds, and homed can still grow unmanaged homes. On affected systems, sign
out before signing in as another user. Back up data and provide enough storage
for concurrent use before migrating existing accounts.

### Installer and temporary desktops

The installer and first boot share `ui/setup.py` for fullscreen navigation,
theme changes and exit dialogs. Both block exit during active work and recheck
before restarting or shutting down. Both temporary accounts disable screen
locking. The live session disables sleep. First boot inhibits sleep and lid
switches only while setup runs.

In `installer/`, `backend.py` coordinates disk checks (`devices.py`), system
installation (`deployment.py`) and key handling (`recovery.py`). The helper
compares the confirmed disk snapshot in `--expected-disk` with the selected
device and rechecks the kernel disk sequence before erasure. A missing sequence
or changed identity stops installation.

The owner enrolls the boot certificate through MokManager and unlocks the LUKS
root volume with the recovery key on first boot. Optional TPM unlock binds PCRs
7, 12 and 13 and requires a signed PCR 11 policy. systemd-homed manages
encrypted user homes, which unlock with their account passwords.

On sealed systems the last setup page offers TPM unlock by default. Turning it
off omits the recovery key from the request and leaves the disk unchanged. The
helper creates or authenticates the first administrator before passing the key
through a pipe to `mertensia-reseal-root --firstboot`. It never saves the key in
the account or setup record. This mode requires the sealed PCR public key and
signed policy and does not replace existing TPM slots. The helper checks both
unlock methods before committing setup. A failure leaves setup open for an
authenticated retry or completion without another enrollment attempt.

Installer helpers emit newline-delimited JSON events. Installation retains its
temporary LUKS key until the UI sends `confirm-recovery` on stdin and unlock/key
removal checks succeed. New installations format the encrypted ext4 root with
the fs-verity feature enabled. A sealed composefs deployment uses that feature
to verify filesystem objects against the digest in its signed UKI. See
[recovery](recovery.md) for interrupted installs and key handling.

## Working on the repository

Follow [CONTRIBUTING.md](../CONTRIBUTING.md) for checks and formatting. Use
[fixture previews](../branding/README.md) for GTK changes and
[disposable VM tests](testing.md) for installation, login and update behavior.
Run a single suite from the repository root by matching its filename.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_accounts_backend.py'
```

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
