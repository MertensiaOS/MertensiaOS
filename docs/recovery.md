# Recovery and backups

## Which recovery steps do I need?

- **The installer stopped.**
  [Stay in the live session and recover the key](#interrupted-installation).
- **The computer asks for a key before sign-in.**
  [Unlock the system with your saved key](#tpm-or-secure-boot-changes).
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

For a new installation, select **Require the root recovery key at every
startup** on the disk erasure confirmation screen. Keep the generated key
outside the computer and available when the machine starts.

For an existing installation, sign in and run:

```sh
sudo mertensia-reseal-root --disable-tpm-unlock
```

The tool checks the key before and after removing TPM unlock. The change
persists across upgrades and rollbacks. To restore automatic unlock,
[reseal the root volume](#tpm-or-secure-boot-changes). If you suspect boot files
were changed, use trusted recovery media before entering the key.

## Interrupted installation

**Keep the computer running until you have saved the recovery key.** Restarting
erases any keys held only in the live session. On **Installation stopped**, read
**What to do next** and use the command shown under **Error details**. If you
need help, copy the report outside the live session and follow the
[support guidance](../SUPPORT.md) before sharing it.

### Installer recovery commands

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
Restart and verify automatic unlock before putting the saved key away.

For [experimental sealed images](building.md#owner-enrolled-uki-prototype),
resealing also requires the signed UKI's PCR policy.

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
