#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${1:?Usage: validate-image.sh LOCAL_PAYLOAD_IMAGE}"
for command in podman sha256sum python3; do
  command -v "$command" >/dev/null || { echo "Missing dependency: $command" >&2; exit 2; }
done
TRUST_DIR="$ROOT_DIR/system/config/containers"
EXPECTED_POLICY="$(<"$TRUST_DIR/policy.json")"
EXPECTED_BOOTC_POLICY="$(<"$TRUST_DIR/bootc-policy.json")"
EXPECTED_REGISTRIES_SHA256="$(sha256sum <"$TRUST_DIR/registries.yaml")"
EXPECTED_FULCIO_SHA256="$(sha256sum <"$TRUST_DIR/fulcio.crt")"
EXPECTED_REKOR_SHA256="$(sha256sum <"$TRUST_DIR/rekor.pub")"
EXPECTED_BROWSER_MANAGED="$(<"$ROOT_DIR/system/config/brave/policies/managed/mertensia.json")"
EXPECTED_BROWSER_RECOMMENDED="$(<"$ROOT_DIR/system/config/brave/policies/recommended/mertensia.json")"
DESKTOP_CHECKS="$(<"$ROOT_DIR/scripts/check-desktop-policy.py")"
# Pass the checks and public trust data as arguments without binding host paths
# into the image. This keeps the expected policy external on SELinux hosts too.
podman run --rm --entrypoint /usr/bin/bash "$IMAGE" -euc "$(cat <<'BASH'
  set -o pipefail
  python3 -c "${8:?Missing desktop policy checks}" --setuid-only
  if test -f /usr/lib/mertensia/sealed/mok.der; then
    # The validated source was split into a composefs root and one UKI.
    # The ordinary lint and Plymouth checks require the unsplit kernel.
    test -s /usr/lib/mertensia/sealed/pcr.pem
    test -s /usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed
    ukis=(/boot/EFI/Linux/*.efi)
    test "${#ukis[@]}" -eq 1 && test -s "${ukis[0]}" || exit 1
  else
    bootc container lint --fatal-warnings --no-truncate
    for initrd in /usr/lib/modules/*/initramfs.img; do
      /usr/libexec/mertensia-check-plymouth-initrd "$initrd"
    done
  fi
  test "$(plymouth-set-default-theme)" = mertensia
  test "$(fc-match -f '%{file}' Figtree)" = /usr/share/fonts/mertensia/Figtree-Variable.ttf
  shopt -s nullglob
  for test_artifact in \
      /usr/lib/systemd/system/mertensia-integration* \
      /usr/lib/systemd/system/greenboot-healthcheck.service.d/*mertensia-integration* \
      /usr/lib/greenboot/check/required.d/*mertensia-integration* \
      /usr/lib/greenboot/check/wanted.d/*mertensia-integration* \
      /etc/greenboot/check/required.d/*mertensia-integration* \
      /etc/greenboot/check/wanted.d/*mertensia-integration* \
      /usr/libexec/mertensia-integration* \
      /etc/systemd/system/mertensia-integration* \
      /etc/systemd/system/*.wants/mertensia-integration* \
      /usr/lib/bootc/install/*mertensia-integration* \
      /usr/share/mertensia-integration \
      /usr/share/mertensia-flatpak-tests \
      /usr/share/mertensia-keyring-tests; do
    if [[ -e "$test_artifact" || -L "$test_artifact" ]]; then
      echo "Refusing to release an integration artifact: $test_artifact" >&2
      exit 1
    fi
  done
  test -x /usr/libexec/mertensia-boot-health
  test -x /usr/libexec/mertensia-boot-health-notify
  test -x /usr/libexec/mertensia-home-storage
  test -f /usr/lib/systemd/system/mertensia-home-storage.service
  test -L /etc/systemd/system/timers.target.wants/mertensia-home-storage.timer
  test -x /usr/bin/mertensia-update
  test -x /usr/bin/mertensia-system
  test -x /usr/libexec/mertensia-update-helper
  test -f /usr/share/applications/org.mertensia.System.desktop
  test -f /usr/share/polkit-1/actions/org.mertensia.Updates.policy
  test -f /usr/share/polkit-1/rules.d/49-mertensia-updates.rules
  test -L /etc/systemd/system/timers.target.wants/bootc-fetch-apply-updates.timer
  test -L /etc/systemd/system/greenboot-success.target.wants/mertensia-update-status.service
  test -L /etc/systemd/system/bootc-status-updated.target.wants/mertensia-update-status.service
  test -L /etc/systemd/user/gnome-session.target.wants/gnome-software.service
  rpm -q gnome-software
  if [[ -f /usr/share/wayland-sessions/plasma.desktop ]]; then
    rpm -q plasma-discover plasma-discover-flatpak plasma-desktop dolphin konsole kate xdg-desktop-portal-kde \
      mertensia-plasma kf6-kimageformats
    test "$(kreadconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage)" = org.kde.breeze.desktop
    grep -Fxq Image=mertensia-quiet-bloom /usr/share/plasma/look-and-feel/org.kde.breeze.desktop/contents/defaults
    for package in nautilus ptyxis gnome-text-editor gnome-remote-desktop rygel; do
      if rpm -q "$package" >/dev/null; then
        echo "Unexpected GNOME package on Plasma: $package" >&2
        exit 1
      fi
    done
    test -f /usr/share/plasma/wallpapers/org.kde.color/contents/config/main.xml
    test "$(kreadconfig6 --file kscreenlockerrc --group Greeter --key WallpaperPlugin)" = org.kde.color
    test -L /etc/systemd/user/graphical-session.target.wants/gnome-software.service
    test /etc/systemd/user/plasma-workspace.target.wants/oo7-daemon.service -ef /usr/lib/systemd/user/oo7-daemon.service
    units=$(XDG_RUNTIME_DIR=/tmp systemd-analyze --user verify plasma-workspace.target 2>&1) || {
      echo "$units" >&2
      exit 1
    }
    if grep -Fq 'ordering cycle' <<< "$units"; then
      echo "$units" >&2
      exit 1
    fi
    test -f /usr/lib64/qt6/plugins/discover/flatpak-backend.so
    for backend in /usr/lib64/qt6/plugins/discover/*-backend.so; do
      case "${backend##*/}" in
        flatpak-backend.so|appstream-preview-backend.so) ;;
        *) echo "Unexpected Discover backend $backend" >&2; exit 1 ;;
      esac
    done
    if rpm -q plasma-discover-notifier >/dev/null; then
      echo "Discover must not schedule unattended updates" >&2
      exit 1
    fi
  else
    rpm -q nautilus ptyxis gnome-text-editor
    if rpm -q plasma-desktop >/dev/null; then
      echo "Unexpected Plasma desktop on GNOME" >&2
      exit 1
    fi
  fi
  rpm -q brave-origin
  if rpm -q brave-browser >/dev/null; then
    echo "Payload includes standard Brave" >&2
    exit 1
  fi
  if rpm -q chromium >/dev/null; then
    echo "Payload includes Fedora Chromium" >&2
    exit 1
  fi
  test -x /usr/bin/brave-origin-stable
  test -x /opt/brave.com/brave-origin/brave
  test -x /opt/brave.com/brave-origin/chrome-sandbox
  test -s /opt/brave.com/brave-origin/LICENSE
  test -f /usr/lib64/gnome-software/plugins-23/libgs_plugin_flatpak.so
  if find /usr/lib64/gnome-software -name 'libgs_plugin_*.so' | grep -E '/libgs_plugin_(packagekit|dnf5|rpm-ostree|fwupd|epiphany|dkms)\.so$'; then
    echo "Payload includes an excluded GNOME Software update backend" >&2
    exit 1
  fi
  test ! -e /usr/share/flatpak/preinstall.d/mertensia.preinstall
  test ! -e /usr/lib/systemd/system/mertensia-flatpak-preinstall.timer
  test "$(gsettings get org.gnome.software download-updates)" = true
  test "$(gsettings get org.gnome.software download-updates-notify)" = true
  test "$(gsettings get org.gnome.software refresh-when-metered)" = false
  test "$(gsettings get org.gnome.software allow-updates)" = true
  grep -Fx 'ExecStart=/usr/bin/mertensia-update stage' /usr/lib/systemd/system/bootc-fetch-apply-updates.service.d/50-mertensia-stage.conf
  if grep -E -- '--apply|systemctl.*reboot' /usr/lib/systemd/system/bootc-fetch-apply-updates.service.d/50-mertensia-stage.conf; then
    echo "Automatic update override requests a restart" >&2
    exit 1
  fi
  test -x /usr/lib/greenboot/check/required.d/50-mertensia-desktop.sh
  test -s /usr/lib/bootupd/grub2-static/configs.d/08_greenboot.cfg
  test -L /etc/systemd/system/graphical.target.wants/greenboot-healthcheck.service
  test ! -L /etc/systemd/system/multi-user.target.wants/greenboot-healthcheck.service
  test -L /etc/systemd/system/ostree-finalize-staged.service.requires/greenboot-set-rollback-trigger.service
  test -L /etc/systemd/system/greenboot-success.target.wants/mertensia-boot-health-status.service
  test "$(readlink /etc/systemd/user/grub-boot-success.timer)" = /dev/null
  for test_user in testing integration_admin integration_user; do
    if getent passwd "$test_user" >/dev/null; then
      echo "Refusing to release a development image with account $test_user" >&2
      exit 1
    else
      account_status=$?
      if [[ "$account_status" != 2 ]]; then
        echo "Could not check the image for development account $test_user" >&2
        exit 1
      fi
    fi
  done
  [[ "$(rpm -q --qf '%{RELEASE}' skopeo)" == *.mertensia1 ]]
  python3 - "$@" <<'PY'
import configparser
import hashlib
import json
from pathlib import Path
import sys

expected_owner = 0
browser_root = Path("/etc/brave/policies")
for level, expected in (("managed", sys.argv[3]), ("recommended", sys.argv[4])):
    policy_path = browser_root / level / "mertensia.json"
    actual_values = json.loads(policy_path.read_text())
    expected_values = json.loads(expected)
    if (actual_values != expected_values or
            any(type(actual_values[key]) is not type(value) for key, value in expected_values.items())):
        raise SystemExit(f"Brave {level} policies differ from release defaults")
    for path in (browser_root, policy_path.parent, policy_path):
        metadata = path.stat()
        mode = 0o755 if path.is_dir() else 0o644
        if path.is_symlink() or metadata.st_uid != expected_owner or metadata.st_gid != expected_owner or metadata.st_mode & 0o7777 != mode:
            raise SystemExit(f"Unsafe Brave policy ownership or permissions: {path}")
launcher = ["/usr/bin/brave-origin-stable", "--skip-origin-startup-dialog"]
for name in ("brave-origin.desktop", "com.brave.Origin.desktop"):
    desktop = configparser.ConfigParser(interpolation=None)
    desktop.read(Path("/usr/share/applications") / name)
    for section, arguments in (
        ("Desktop Entry", ["%U"]),
        ("Desktop Action new-window", []),
        ("Desktop Action new-private-window", ["--incognito"]),
    ):
        if desktop.get(section, "Exec", fallback="").split() != launcher + arguments:
            raise SystemExit(f"Incorrect Brave Origin launch command in {name} [{section}]")
handlers = configparser.ConfigParser(interpolation=None)
handlers.read("/usr/share/applications/gnome-mimeapps.list")
for mime in ("x-scheme-handler/http", "x-scheme-handler/https", "text/html", "application/xhtml+xml"):
    if handlers.get("Default Applications", mime, fallback="") != "brave-origin.desktop;":
        raise SystemExit(f"Missing Brave Origin default handler: {mime}")
if "GREENBOOT_MAX_BOOT_ATTEMPTS=3" not in Path("/etc/greenboot/greenboot.conf").read_text().splitlines():
    raise SystemExit("Payload does not use the release Greenboot retry policy")
for policy_file, expected in (
    ("/etc/containers/policy.json", sys.argv[1]),
    ("/etc/containers/mertensia-bootc-policy.json", sys.argv[5]),
):
    policy = json.loads(Path(policy_file).read_text())
    if policy != json.loads(expected):
        raise SystemExit(f"Payload signature policy differs from the release policy: {policy_file}")
for path, expected, label in (
    ("/etc/containers/registries.d/mertensia.yaml", sys.argv[2], "signature registry configuration"),
    ("/etc/pki/containers/mertensia-fulcio.crt", sys.argv[6], "Fulcio trust root"),
    ("/etc/pki/containers/mertensia-rekor.pub", sys.argv[7], "Rekor trust root"),
):
    if hashlib.sha256(Path(path).read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Payload {label} differs from the release configuration")

PY
BASH
)" mertensia-image-validation "$EXPECTED_POLICY" "${EXPECTED_REGISTRIES_SHA256%% *}" \
  "$EXPECTED_BROWSER_MANAGED" "$EXPECTED_BROWSER_RECOMMENDED" "$EXPECTED_BOOTC_POLICY" \
  "${EXPECTED_FULCIO_SHA256%% *}" "${EXPECTED_REKOR_SHA256%% *}" \
  "$DESKTOP_CHECKS"
python3 "$ROOT_DIR/scripts/audit-distribution.py" "$IMAGE"
