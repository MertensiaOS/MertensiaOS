#!/usr/bin/env bash
set -euo pipefail

# selinux-policy-targeted updates install stock modules under /var, while
# Fedora bootc reads /etc. Keep other priorities and rebuild before flattening.
if [[ -d /var/lib/selinux/targeted/active/modules/100 ]]; then
    grep -Fxq 'store-root=/etc/selinux' /etc/selinux/semanage.conf
    rm -rf /etc/selinux/targeted/active/modules/100
    mv /var/lib/selinux/targeted/active/modules/100 /etc/selinux/targeted/active/modules/
    semodule -n -B -s targeted
    rm -rf /var/lib/selinux/targeted
fi

install -m0644 /run/identity/os-release /usr/lib/os-release
install -m0644 /run/identity/system-release /usr/lib/mertensiaos-release
# The upstream OSTree object store contains copies of the original release
# files. Ship a plain bootc filesystem, as in the release rechunk step.
rm -rf /sysroot/ostree
ln -sfn mertensiaos-release /usr/lib/fedora-release
ln -sfn ../usr/lib/os-release /etc/os-release
printf 'cpe:/o:mertensiaos:mertensiaos:45\n' > /usr/lib/system-release-cpe
# Keep the signed shim and its vendor directory. Fallback firmware reads
# the separate UTF-16 CSV to name the boot entry.
python3 - <<'PYTHON'
from pathlib import Path

[csv] = Path("/usr/lib/efi/shim").glob("*/EFI/fedora/BOOTX64.CSV")
entry = csv.read_text(encoding="utf-16")
if not entry.startswith("shimx64.efi,Fedora,"):
    raise SystemExit("Unexpected shim fallback entry")
csv.write_text(entry.replace("Fedora", "MertensiaOS"), encoding="utf-16")
PYTHON
ln -sfn ../usr/lib/mertensiaos-release /etc/system-release && \
    ln -sfn ../usr/lib/mertensiaos-release /etc/redhat-release && \
    ln -sfn ../usr/lib/mertensiaos-release /etc/fedora-release

dnf clean all
python3 /run/identity-build/locked-rpms.py clean-state
find /var/log -type f -delete
