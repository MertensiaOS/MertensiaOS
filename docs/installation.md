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
[Discord](https://discord.gg/BXJByrmMr) if you need help finding a
project-published installer. Follow the
[ISO verification instructions](releases.md#verification) before writing it.

1. Plug in a USB drive you can erase. Open a USB image writer and select the
   downloaded ISO as a local image.
1. Choose the USB drive by its name and capacity, then write the image. This
   replaces everything on the USB drive.
1. Restart with the drive attached and choose its UEFI entry from the computer's
   boot menu. Leave Secure Boot enabled.

## Install and save the root recovery key

The installer starts automatically. In a slow, software-emulated VM, the login
manager may show a sign-in screen before the installer finishes starting. Wait
for the installer to come forward. If the prompt persists, send **Ctrl+Alt+F2**
to the guest to reach the second virtual terminal. The live installer does not
require a username or password.

1. Open **Install MertensiaOS** in the live session and select **Start
   installation**.
1. Let the installer check the firmware, TPM and memory. Select **Choose a
   disk** when the checks pass.
1. Identify the target by its model, capacity and device path. Confirm that your
   backup is available. Type `ERASE` and select **Erase disk and install**.
1. When the root recovery key appears, save or write it down somewhere secure
   outside the live system. Keep it accessible without this computer.
1. Confirm that you saved the key, select **Finish installation**, then restart
   and remove the installation media.

If installation stops after preparing the disk, see
[interrupted installation](recovery.md#interrupted-installation) before
restarting. The live session may still hold the recovery key.

## Set up your desktop

On first boot, choose a device name, language, keyboard layout and time zone. If
a slow VM shows the greeter again before you have created an account, send
**Ctrl+Alt+F2** to return to setup. If the regional options fail to load, select
**Retry loading settings**.

Create your first administrator account with **Create account**, then use its
password to sign in. If account creation times out, wait a minute and try again
with the same username and password. Setup checks for an existing encrypted home
before resuming. The password unlocks your encrypted home. Keep it separately
from the root recovery key, which unlocks the system volume.

Once you sign in, [find and install apps](desktop.md#install-apps) or
[check for updates](updates.md#desktop-controls).
