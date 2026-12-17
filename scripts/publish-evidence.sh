#!/usr/bin/env bash
# Trusted main workflows only. Publish evidence before its associated binary.
set -euo pipefail
stage="${1:?Expected fixture, candidate, payload, installer or lock}"
desktop="${2:?Supply the desktop}"
version="${3:?Supply the version}"
image="${4:?Supply the local payload}"
installer="${5:-}"
[[ "$desktop" == gnome || "$desktop" == plasma ]]
[[ "$version" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]]
case "$stage" in
  payload|installer)
    [[ "${TESTED_DIGEST:-}" =~ ^sha256:[a-f0-9]{64}$ ]]
    python3 scripts/build-inputs.py check-retention >/dev/null ;;
  fixture|candidate)
    python3 scripts/build-inputs.py check-retention >/dev/null ;;
  lock)
    [[ "$version" == "lock-$(python3 scripts/build-inputs.py revision)" ]] ;;
  *) exit 2 ;;
esac
if [[ "$stage" == installer ]]; then [[ -n "$installer" ]]; fi
revision="$(python3 scripts/build-inputs.py revision)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
directory="$desktop-$version"
root="$work/context/$directory"
mkdir -p "$root"
args=(--desktop "$desktop" --version "$version" --image "$image")
if [[ -n "$installer" ]]; then args+=(--installer-image "$installer"); fi
python3 scripts/audit-distribution.py "$image" ${installer:+"$installer"}
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$PWD"
for tool in sources sbom; do
  python3 "scripts/release-$tool.py" "${args[@]}" --output "$root/$tool"
  [[ -n "$(find "$root/$tool" -type f -size +0c -print -quit)" ]] || {
    echo "Missing $tool evidence" >&2
    exit 1
  }
done
test -s "$root/sbom/mertensiaos-$desktop-payload.cdx.json"
/usr/bin/python3 scripts/export-release-notices.py "$image" "$root/sbom/payload-notices"
if [[ -n "$installer" ]]; then
  test -s "$root/sbom/mertensiaos-$desktop-installer.cdx.json"
  /usr/bin/python3 scripts/export-release-notices.py "$installer" "$root/sbom/installer-notices"
fi
scope=()
if [[ "$stage" == lock ]]; then scope=(--retention); fi
python3 scripts/check-public-sources.py --base "${SOURCE_BASE_URL:?}" --sha256 "${SOURCE_INDEX_SHA256:?}" \
  --image "$image" --directory "$root/sources" "${scope[@]}"
# Do not allow symlinks or devices to escape the evidence directory.
[[ -z "$(find "$root" ! -type d ! -type f -print -quit)" ]]
{
  printf 'stage=%s\ndesktop=%s\nversion=%s\n' "$stage" "$desktop" "$version"
  payload_id="$(podman image inspect --format '{{.Id}}' "$image")"
  printf 'lock=%s\npayload=%s\n' "$revision" "$payload_id"
  if [[ -n "$installer" ]]; then
    installer_id="$(podman image inspect --format '{{.Id}}' "$installer")"
    printf 'installer=%s\n' "$installer_id"
  fi
  if [[ -n "${TESTED_DIGEST:-}" ]]; then printf 'tested=%s\n' "$TESTED_DIGEST"; fi
} > "$root/subject.txt"
(
  cd "$root"
  find sources sbom subject.txt -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS
  sha256sum --check --quiet SHA256SUMS
)
if [[ "$stage" == payload || "$stage" == installer ]]; then
  cosign sign-blob --yes --bundle "$root/SHA256SUMS.sigstore.json" "$root/SHA256SUMS"
  bash scripts/verify-release.sh --checksums "$root/SHA256SUMS"
fi
repo=ghcr.io/mertensiaos/mertensiaos-integration
key="$(printf '%s' "$version" | sha256sum | cut -d' ' -f1)"
tag="$repo:evidence-$stage-$desktop-$key"
# Production versions can be retried after evidence was already pushed.
case "$stage" in
  lock|payload|installer) tag="$tag-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}" ;;
esac
if skopeo inspect --raw "docker://$tag" >/dev/null 2>"$work/error"; then
  echo "Evidence tag already exists: $tag" >&2
  exit 1
elif ! grep -Eqi 'manifest[ _]unknown|name[ _]unknown' "$work/error"; then
  cat "$work/error" >&2
  exit 1
fi
printf 'FROM scratch\nCOPY . /evidence/\n' > "$work/Containerfile"
podman build --network=none --iidfile "$work/id" -f "$work/Containerfile" "$work/context"
id="$(cat "$work/id")"
podman push --digestfile "$work/digest" "$id" "docker://$tag"
digest="$(cat "$work/digest")"
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
# Verify anonymous access to all blobs, independently of root's registry login.
skopeo copy --src-no-creds --preserve-digests "docker://$repo@$digest" "dir:$work/verified"
[[ "$(skopeo inspect --no-creds --no-tags --format '{{.Digest}}' "docker://$tag")" == "$digest" ]]
printf 'Evidence for %s/%s (%s) `%s` = `%s@%s`\n' "$desktop" "$version" "$stage" "$tag" "$repo" "$digest" | tee -a "${GITHUB_STEP_SUMMARY:?}"
if [[ "$stage" == installer ]]; then
  printf '%s@%s\n' "$repo" "$digest" > output/installer/EVIDENCE
fi
podman image rm "$id"
