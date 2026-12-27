# Boot health and automatic recovery

MertensiaOS installs the Fedora® Rust Greenboot package and enables automatic
recovery on systems installed through the supported encrypted-disk installer.
Automatic OS updates stage with bootc; users choose when to restart. Greenboot
does not download updates or roll back user data. After automatic recovery, OS
staging pauses until an administrator acknowledges the recovery. See
[automatic updates](updates.md).

The GRUB behavior below applies to the development OSTree installation. The
production [sealed installation](recovery.md#sealed-boot-trials) runs the same
desktop checks with a mounted EFI partition and systemd-boot counting. Its
240-second service timeout includes boot confirmation and fallback handling.

## What a healthy boot means

The desktop health check runs when the system starts `graphical.target`. It
allows up to 120 seconds for local desktop readiness, with a 150-second systemd
service timeout. The check requires:

- An accessible LUKS mapping backing the installed root, a writable `/var`, and
  an accessible `/boot` and GRUB environment.
- Active GDM, systemd-homed and AccountsService services, and responsive homed
  and AccountsService D-Bus methods.
- Successful completion of MertensiaOS's login-user synchronization. This
  oneshot service normally becomes inactive after succeeding.

No users need to exist yet. First-boot setup may be unfinished, and encrypted
homes may remain locked. Network connectivity, DNS, registry access, application
updates and a logged-in GNOME session are not health criteria. The upstream
`greenboot-default-health-checks` package is deliberately omitted.

The live installer and the unencrypted direct development VM image mask recovery
services and omit the notification autostart entry. They cannot establish that
recovery works on an installed, encrypted system.

## Retry and rollback behavior

Greenboot owns the GRUB retry counter. `GREENBOOT_MAX_BOOT_ATTEMPTS=3` sets the
retry budget in `/etc/greenboot/greenboot.conf`. Successful boot clears the
counter. After repeated failures, Greenboot requests rollback when a previous
deployment is available. GRUB can also fall back if it cannot load the updated
entry. Greenboot makes that fallback permanent.

A fresh installation or failed fallback can require manual recovery. Firmware
errors, a locked root volume or a hung kernel can prevent Greenboot from
running. Rollback preserves `/var` and encrypted homes. Keep separate
[backups](recovery.md).

## Recovery notifications

After a successful automatic fallback, a separate service records a recovery
event in `/var/lib/mertensia/boot-health/recovery.json`. The root-owned file is
readable by desktop users and contains only the event and boot IDs, UTC time and
restored image digest. Event collection never controls boot success.

Each user receives one notification per automatic recovery. Delivery retries if
the notification service is unavailable. Setup and manual rollbacks stay quiet.
Inspect the failure before
[resuming updates](update-reference.md#after-recovery-or-manual-rollback).

## Inspect and configure

```sh
systemctl status greenboot-healthcheck.service greenboot-success.target
journalctl -b -u greenboot-healthcheck.service
journalctl -b -1 -u greenboot-healthcheck.service
sudo grub2-editenv /boot/grub2/grubenv list
bootc status
cat /var/lib/mertensia/boot-health/recovery.json
journalctl -b -u mertensia-boot-health-status.service
```

The event file does not exist until the first confirmed automatic recovery.
Greenboot also writes `/etc/motd.d/boot-status`. Persistent journaling is
enabled with a 128 MiB journal limit so previous-boot rollback diagnostics
survive. Health-check output reports local service states without home records,
account passwords or recovery keys.

Administrators can change the retry budget in `/etc/greenboot/greenboot.conf`.
To exclude the MertensiaOS desktop check temporarily, add its exact basename:

```ini
DISABLED_HEALTHCHECKS=("50-mertensia-desktop.sh")
```

This removes the desktop check from the acceptance criteria, so use it only
while diagnosing a failed system. Remove that entry to restore the check.
Greenboot also supports administrator checks in
`/etc/greenboot/check/required.d` and non-blocking checks in
`/etc/greenboot/check/wanted.d`. Changes take effect on the next boot; the
packaged health service refuses manual restarts.

If recovery fails, select a working deployment in GRUB, inspect the journal and
use `sudo bootc rollback` followed by a reboot as appropriate. If no deployment
can unlock root or reach userspace, use the live installer and the documented
root recovery procedures. Changing TPM or Secure Boot state may require the
saved root recovery key regardless of Greenboot.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
