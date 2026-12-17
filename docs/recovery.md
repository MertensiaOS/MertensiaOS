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

The tool verifies the saved root recovery key before removing TPM enrollments
from the LUKS header, then checks that the key still works. The header is shared
across OS deployments, so upgrades and rollbacks keep the manual unlock
requirement. To restore automatic unlock, follow the reseal procedure below.

Requiring manual unlock removes unattended TPM unlock. The standalone initramfs
still needs a separate integrity solution. If you suspect boot files were
changed, use trusted recovery media before entering the key.

## Interrupted installation

On the **Installation stopped** screen, read **What to do next**. If the
installer says it still has your recovery key, keep the computer running. Use
the recovery command shown under **Error details** to save the key before
restarting. The report tells you whether you can finish installation or only
recover the key.

If you need help, select **Copy error details** and save them somewhere outside
the live session. See [support](../SUPPORT.md) before sharing the report.

### Installer recovery commands

The installer keeps temporary keys in the root-only directory
`/run/mertensia-install-state` until reboot. The commands below use the target's
stable `/dev/disk/by-id/...` path shown in the installer.

```sh
pkexec /usr/libexec/mertensia-installer-helper resume --disk /dev/disk/by-id/REPLACE_WITH_TARGET
```

`resume` never repartitions. It checks the disk identity and LUKS UUID, verifies
unlock methods and shows the retained recovery key. Save it outside the live
system, then type `confirm-recovery` and press Enter to finalize.

If deployment creation did not finish, recover the key first:

```sh
pkexec /usr/libexec/mertensia-installer-helper recover --disk /dev/disk/by-id/REPLACE_WITH_TARGET
```

Save the displayed key, then type `confirm-recovery` and press Enter. This
completes key recovery and releases the retained state. A partial deployment may
not be bootable. A fresh installation will erase the selected disk again. If you
reboot before saving retained keys, the live session's temporary key files are
lost.

Never delete retained state or change its permissions to bypass a recovery
error. The helper refuses another installation while a recoverable attempt is
pending and prevents concurrent helpers from operating on the shared target or
mapping.

If formatting failed before an encrypted header was created, the error can
instead offer `discard-prepared`. This command independently verifies the disk,
partition and absence of an encrypted header before deleting unused key state:

```sh
pkexec /usr/libexec/mertensia-installer-helper discard-prepared --disk /dev/disk/by-id/REPLACE_WITH_TARGET
```

Use it only when offered by the helper. Any probe error, unreadable device or
existing header prevents discarding. The diagnostic explicitly identifies when
restarting an unused preparation attempt is safe.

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

On a sealed composefs boot, resealing requires the PCR policy supplied by the
signed UKI. It binds unlock to that policy's signing key for PCR 11 and to the
current Secure Boot and EFI companion measurements in PCRs 7, 12 and 13. The
sealed UKI provides policy signatures for early root unlock and for enrollment
from the running system. The disposable encrypted VM test confirmed recovery-key
boot, signed-policy enrollment from the running system, and a subsequent boot
that unlocked root through the same virtual TPM without prompting.

## Homes and account passwords

Your home folder has its own encryption. Even an administrator needs your
password to unlock it. If you forget the password, use a separate backup of your
files. Another administrator can help you
[create an account](accounts.md#add-a-user) to restore them into.

While you can still sign in, copy important files to a separate drive or backup
service and test that you can open them from there.

First-boot account creation is retryable before its completion marker commits.
Once the marker commits, the setup identity loses authorization and the app
moves to login. If the handoff fails, restart as instructed on the completion
screen. Your first account is already set up.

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
