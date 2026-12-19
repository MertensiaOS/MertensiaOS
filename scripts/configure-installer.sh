#!/usr/bin/env bash
# Configure the assembled installer filesystem in one image layer.
set -euo pipefail

boot_layout=ostree
if [[ -f /var/mnt/installer-boot-layout ]]; then
  read -r boot_layout < /var/mnt/installer-boot-layout
  [[ "$boot_layout" == sealed-composefs ]]
fi

# Each subshell preserves the failure boundary of the original RUN command.
(
  rm -f \
      /etc/xdg/autostart/org.mertensia.BootHealth.desktop \
      /etc/xdg/autostart/mertensia-firstboot.desktop \
      /usr/share/applications/org.mertensia.Accounts.desktop \
      /usr/share/applications/org.gnome.Tour.desktop \
      /usr/share/dbus-1/services/org.gnome.Tour.service
)

python3 /run/mertensia-build/clean-desktop.py --installer
python3 /run/mertensia-build/check-desktop-policy.py

# The live installer can invoke bootc from a system service. Fedora policy
# already covers direct invocations from the unconfined desktop session.
semodule -n -i /usr/share/mertensia-installer/mertensia-live-bootc.cil

# The ISO build embeds the already verified payload at this root-owned path.
# Allow that local source only in the live image's bootc image proxy policy.
python3 - <<'PY'
import json
from pathlib import Path

path = Path("/etc/containers/mertensia-bootc-policy.json")
policy = json.loads(path.read_text())
policy["transports"]["oci"] = {
    "/usr/lib/mertensia-installer/payload": [{"type": "insecureAcceptAnything"}],
}
path.write_text(json.dumps(policy, indent=2) + "\n")
PY

(
  # The live filesystem has no installed boot disk for bootupd to update.
  systemctl mask bootloader-update.service
  systemctl mask greenboot-healthcheck.service greenboot-set-rollback-trigger.service \
        greenboot-success.target mertensia-boot-health-status.service \
        bootc-fetch-apply-updates.timer bootc-fetch-apply-updates.service mertensia-update-status.service && \
      systemctl --global mask gnome-software.service
)

(
  systemd-sysusers /usr/lib/sysusers.d/mertensia-installer.conf
)

(
  glib-compile-schemas --strict /usr/share/glib-2.0/schemas
)

(
  fc-cache -f /usr/share/fonts/mertensia
)

(
  mkdir -p \
        /usr/lib/mertensia-installer \
        /usr/lib/bootc-image-builder && \
      sed -e "s|@SOURCE_IMAGE@|${SOURCE_IMAGE}|g" \
          -e "s|@SOURCE_IMAGE_SIZE@|${SOURCE_IMAGE_SIZE:-}|g" \
          -e "s|@TARGET_IMAGE@|${TARGET_IMAGE}|g" \
          -e "s|@BOOT_LAYOUT@|$boot_layout|g" \
          -e "s|@BUILD_MODE@|${BUILD_MODE}|g" \
          /tmp/install.conf.in > /usr/lib/mertensia-installer/install.conf && \
      rm -f /tmp/install.conf.in && \
      ln -sfn ../image-builder/bootc/iso.yaml /usr/lib/bootc-image-builder/iso.yaml && \
      chmod 0755 /usr/bin/mertensia-installer /usr/libexec/mertensia-installer-helper && \
      dnf clean all && \
      rm -rf /run/dnf /var/lib/dnf/repos && \
      python3 /run/mertensia-build/locked-rpms.py clean-state && \
      find /var/log -type f -delete
)

(
  kernel="$(find /usr/lib/modules -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort -V | tail -n1)" && \
      test -n "$kernel" && \
      DRACUT_NO_XATTR=1 dracut --force --reproducible --no-hostonly --zstd \
        --add "dmsquash-live dmsquash-live-autooverlay crypt systemd systemd-cryptsetup tpm2-tss plymouth" \
        "/usr/lib/modules/${kernel}/initramfs.img" "$kernel" && \
      test -s "/usr/lib/modules/${kernel}/initramfs.img" && \
      /usr/libexec/mertensia-check-plymouth-initrd "/usr/lib/modules/${kernel}/initramfs.img"
)

(
  mkdir -p /boot/efi && \
      cp -a /usr/lib/efi/*/*/EFI /boot/efi/ && \
      test -e /boot/efi/EFI/fedora/shimx64.efi && \
      test -e /boot/efi/EFI/fedora/gcdx64.efi
)
