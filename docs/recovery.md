# Recovery and backups

## Which recovery steps do I need?

- **The installer stopped.**
  [Restart and reinstall MertensiaOS](#interrupted-installation).
- **The computer asks for a key before sign-in.** On first boot,
  [enroll the boot certificate](installation.md#enroll-the-boot-certificate).
  For later boots,
  [unlock the system with your saved key](#tpm-or-secure-boot-changes).
- **The computer started using an older system version.**
  [Review the recovery notification](#after-an-update-fails).
- **You forgot your sign-in password.**
  [Use a backup to recover your files](#homes-and-account-passwords).

## The recovery key and your password

The recovery key you saved at installation unlocks the system disk. Keep a copy
somewhere you can reach without this computer. Your sign-in password unlocks
your personal files. Keep a separate backup of those files in case you lose
access to your account.

## Require the root recovery key at startup

For a new verified installation, turn off **Unlock automatically with the TPM**
on the last setup screen. Keep the generated key outside the computer and
available when the machine starts.

An earlier setup attempt may have enabled automatic unlock even if verification
failed or setup was interrupted. Turning off the switch skips enrollment and
leaves any existing TPM slot in place. To remove it after setup or on an
existing installation, sign in and run:

```sh
sudo mertensia-reseal-root --disable-tpm-unlock
```

The tool checks the key before and after removing TPM unlock. The change
persists across upgrades and rollbacks. To restore automatic unlock,
[reseal the root volume](#tpm-or-secure-boot-changes). If you suspect boot files
were changed, use trusted recovery media before entering the key.

## Interrupted installation

If you can erase the target disk again, restart from the installation media and
[reinstall MertensiaOS](installation.md#install-and-save-the-root-recovery-key).
Check the disk model, capacity and device path before confirming. **Reinstalling
erases the selected disk again.** Save the new recovery key when prompted.

If you need to keep anything on the disk, **stay in the live session**.
Restarting deletes any temporary recovery keys. Follow the steps below before
restarting.

If you need help, select **Copy error details** and save them somewhere outside
the live session. See [support](../SUPPORT.md) before sharing the report.

### Optional advanced recovery

On the **Installation stopped** screen, read **What to do next**. The report
tells you whether you can finish installation or only recover the key. Use the
command shown under **Error details**.

Use only the command offered by the installer, with the exact disk path from its
report. Never delete temporary key files or change their permissions.

**Finish installation.** `resume` checks the disk and unlock methods without
repartitioning. Save the displayed key outside the live system, then type
`confirm-recovery` and press Enter.

```sh
pkexec /usr/libexec/mertensia-installer-helper resume --disk /dev/disk/by-id/REPLACE_WITH_TARGET
```

**Recover just the key.** If deployment failed, use `recover`. Save the key
before entering `confirm-recovery`. This releases the retained state. The disk
may still be unbootable, and reinstalling will erase it.

```sh
pkexec /usr/libexec/mertensia-installer-helper recover --disk /dev/disk/by-id/REPLACE_WITH_TARGET
```

**Discard an unused preparation.** Only use `discard-prepared` when the
installer offers it after formatting failed. The helper must confirm that the
selected partition has no encrypted header before discarding unused keys.

```sh
pkexec /usr/libexec/mertensia-installer-helper discard-prepared --disk /dev/disk/by-id/REPLACE_WITH_TARGET
```

## TPM or Secure Boot changes

If automatic root unlock fails after a firmware update, TPM reset or Secure Boot
change, enter the saved root recovery key at the boot prompt. Once the machine
boots with Secure Boot enabled and a usable TPM, run:

```sh
sudo mertensia-reseal-root
```

Enter the root recovery key when prompted. The tool verifies it, replaces the
TPM enrollment for the current Secure Boot state and retains the recovery slot.
If the replacement TPM rejects an old key after enrollment, the tool verifies
the recovery key, clears the unusable TPM slots and retries enrollment once. If
interrupted at that point, use the recovery key and rerun the command. Restart
and verify automatic unlock before putting the saved key away.

For [sealed images](building.md#owner-enrolled-uki-prototype), resealing also
requires the signed UKI's PCR policy.

## Homes and account passwords

While signed in, copy important files to a separate drive or backup service.
Check that you can open the copies. If you forget your password, neither an
administrator nor the root recovery key can unlock your home. Ask another
administrator to [create an account](accounts.md#add-a-user) and restore your
backup there.

## After an update fails

If an update cannot start, MertensiaOS can return to the previous system
version. Your encrypted home and personal files stay in place. When you sign in,
open the recovery notification to review what happened. Automatic system
downloads stay paused until an administrator
[resumes updates](updates.md#after-recovery-or-manual-rollback).

If the computer still won't start, use [support](../SUPPORT.md) and describe
what you saw on the screen. For service diagnostics and manual intervention, see
[boot health](boot-health.md#inspect-and-configure) and the
[update reference](update-reference.md#after-recovery-or-manual-rollback).

## Sealed boot trials

The sealed updater checks both signing identities and the strict composefs
policy before activating a downloaded update. It adds a three-attempt counter to
the new systemd-boot entry. The previous entry stays uncounted. If the trial
setup fails, shutdown finalization is blocked for that boot. Restart into the
existing system and inspect the update service log.

[systemd boot counting](https://systemd.io/AUTOMATIC_BOOT_ASSESSMENT/)
decrements the counter on each attempt. A stalled machine may still require a
manual reset. An exhausted entry loses priority on the next boot. Boot
completion depends on the desktop health check. When userspace detects a failed
desktop on a new deployment, it requests a bootc rollback and restart only if
the fallback digest matches the last known healthy system. A failed initial
installation or unhealthy fallback requires manual intervention.

On a counted boot the health service runs `systemd-bless-boot good` and checks
that the entry naming the running UKI has lost its counter. A missing EFI
variable while the entry remains counted or a failed confirmation preserves the
previous healthy digest. A confirmed fallback pauses updates until an
administrator resumes them. Both deployments keep the installed EFI executables.
See [loader maintenance](boot-signing.md#loader-maintenance).
