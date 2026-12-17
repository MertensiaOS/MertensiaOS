#!/usr/bin/env bash
set -euo pipefail

# plasma-workspace has an exact-version dependency on the vendor theme.
# Resolve that version only during refresh. Replay uses the signed RPM's header.
if [[ "$1" == refresh ]]; then
    version=$(dnf -q repoquery --latest-limit=1 --queryformat '%{version} %{release}' plasma-workspace.x86_64)
else
    version=$(rpm -qp --qf '%{VERSION} %{RELEASE}' /var/mnt/plasma/plasma-workspace-[0-9]*.x86_64.rpm)
fi
[[ "$version" =~ ^([[:alnum:].~^_]+)\ ([[:alnum:].~^_]+)$ ]]
rpmbuild --define "_topdir /tmp/plasma-build" --define "workspace_version ${BASH_REMATCH[1]}" \
    --define "workspace_release ${BASH_REMATCH[2]}" \
    --define "_rpmdir /out" --define "_buildhost mertensia-build" \
    --define "use_source_date_epoch_as_buildtime 1" \
    --define "build_mtime_policy clamp_to_source_date_epoch" -bb /build/mertensia-plasma.spec
