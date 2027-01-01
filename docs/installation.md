# Install MertensiaOS

Use this guide to check your computer, install from a USB drive and create your
first account. MertensiaOS is still in development. Verify that you can restore
your files from a backup before installing on a physical computer.

> **The installer erases the entire selected disk**, including other operating
> systems and recovery partitions. Installation requires a dedicated disk.

## Check your hardware

| Component       | Requirement                            |
| --------------- | -------------------------------------- |
| Processor       | x86-64                                 |
| Firmware        | UEFI with Secure Boot enabled          |
| Security module | Usable TPM 2.0                         |
| Memory          | At least 3 GiB, with 4 GiB recommended |
| Target disk     | At least 24 GiB                        |

## Prepare the installation media

Choose the GNOME or KDE Plasma edition. Both use the same GNOME-based live
installer and setup screens. The desktop choice takes effect when you sign in to
your new account.

You need the installer ISO and its matching release metadata, checksums and
signature bundle. Installer downloads are published separately from system
updates and availability can vary. Ask in
[Discord](https://discord.gg/pcNcJQUP2J) if you need help finding a
project-published installer. Follow the
[ISO verification instructions](releases.md#verification) before writing it.

1. Plug in a USB drive you can erase. Open a USB image writer and select the
   downloaded ISO as a local image.
1. Choose the USB drive by its name and capacity, then write the image. This
   replaces everything on the USB drive.
1. Restart with the drive attached and choose its UEFI entry from the computer's
   boot menu. Leave Secure Boot enabled.

## Install and save the root recovery key

The installer opens automatically without a password.

1. Select **Start installation**.
1. Let the installer check the firmware, TPM and memory. Select **Choose a
   disk** when the checks pass.
1. Identify the target by its model, capacity and device path. Confirm that your
   backup is available. Type `ERASE` and select **Erase disk and install**.
1. When the root recovery key appears, save or write it down somewhere secure
   outside the live system. Keep it accessible without this computer.
1. Confirm that you saved the key and select **Finish installation**. Record the
   certificate SHA-256 fingerprint on the completion screen before restarting.
   Remove the installation media.

If installation stops and you can erase the selected disk again, restart from
the installation media and repeat the steps above. If you need to keep anything
on the disk, stay in the live session and follow the
[recovery steps](recovery.md#interrupted-installation) before restarting.

## Enroll the boot certificate

In MokManager, choose **Enroll key from disk** and select `mertensia-mok.der` on
the installed disk’s EFI partition. Verify the certificate against the
fingerprint you recorded before confirming enrollment. If you cannot verify it,
stop and check the certificate from trusted installation media. Leave Secure
Boot enabled.

Restart and enter the root recovery key when prompted. This first unlock is
expected. Keep the key handy for the last step of setup.

## Set up your desktop

Choose a device name, language, keyboard layout and time zone. Select **Retry
loading settings** if the regional options fail to load.

Enter your name, username and password for the first administrator account.
Select **Continue**. Your password unlocks your personal files. Keep it separate
from the root recovery key.

## Enable automatic unlock

On **Unlock the system disk**, choose how to start your computer.

- Leave **Unlock automatically with the TPM** on and enter the recovery key you
  saved during installation. You can omit the hyphens. You will still sign in
  with your account password.
- Turn the switch off to skip TPM enrollment. On a fresh installation, you will
  need the recovery key at every startup.

Select **Finish setup**. If the key is rejected, correct it and try again. If
setup cannot confirm automatic unlock, keep the key and turn the switch off to
finish without another attempt. If setup is interrupted, retry with the same
username and password. If the sign-in screen does not open after setup succeeds,
restart the computer.

An interrupted or unsuccessful attempt may already have enabled automatic
unlock. Turning the switch off leaves any existing enrollment in place. To
[require the recovery key at startup](recovery.md#require-the-root-recovery-key-at-startup),
sign in and run `sudo mertensia-reseal-root --disable-tpm-unlock`.

To enable automatic unlock later, sign in and run this command in a terminal.

```sh
sudo mertensia-reseal-root
```

Shut down and power on again to check that the disk unlocks automatically. Keep
the recovery key offline for
[firmware or TPM changes](recovery.md#tpm-or-secure-boot-changes).

Once you sign in, [find and install apps](desktop.md#install-apps) or
[check for updates](updates.md#desktop-controls).
