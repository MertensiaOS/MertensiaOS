#!/usr/bin/env bash
# Runs without production signing keys or OIDC. The caller pins the archive
# checksum to the protected signer's job output before this script runs.
set -euo pipefail
repo=ghcr.io/mertensiaos/mertensiaos
work=${RUNNER_TEMP:?}
archive=$work/archive/sealed.oci
[[ "$SOURCE_DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]]
[[ "$DESKTOP" == gnome || "$DESKTOP" == plasma ]]
[[ $(cat "$work/archive/SOURCE") == "$repo@$SOURCE_DIGEST" ]]
sudo bash scripts/verify-release.sh "$repo@$SOURCE_DIGEST" containers-storage:localhost/mertensiaos:parent
baseline=$(python3 scripts/release-channel.py baseline --desktop "$DESKTOP")
previous=$(sed -n 's/^digest=//p' <<< "$baseline")
expected=$(sudo podman image inspect --format '{{index .Config.Labels "io.github.mertensiaos.upgrade-baseline"}}' localhost/mertensiaos:parent)
[[ "$expected" == "$(sed -n 's/^channel=//p' <<< "$baseline")@$previous" ]]
tag="$repo-integration:sealed-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$DESKTOP"
digest="sha256:$(skopeo inspect --raw "oci-archive:$archive" | sha256sum | cut -d' ' -f1)"
sudo skopeo copy --authfile /root/.docker/config.json --preserve-digests "oci-archive:$archive" "docker://$tag"
image="$repo-integration@$digest"
export COSIGN_PASSWORD=
umask 077
cosign generate-key-pair --output-key-prefix "$work/sealed-key"
sudo env COSIGN_PASSWORD= cosign sign --yes --key "$work/sealed-key.key" \
  --tlog-upload=false --new-bundle-format=false --use-signing-config=false "$image"
rm -f "$work/sealed-key.key"
sudo env MERTENSIA_TEST_PUBLIC_KEY="$work/sealed-key.pub" bash scripts/verify-release.sh \
  --fixture "$image" containers-storage:localhost/mertensiaos:sealed
sudo rm -f /root/.docker/config.json
rm -f "$archive"
mkdir "$work/boot-cert"
sudo podman image inspect --format '{{index .Config.Labels "io.github.mertensiaos.mok-certificate"}}' localhost/mertensiaos:sealed |
  base64 -d | openssl x509 -inform DER -out "$work/boot-cert/mok.pem"
prefix=
if [[ "$DESKTOP" == plasma ]]; then prefix=plasma-; fi
args=()
payload=localhost/mertensiaos:sealed
target="$repo:${prefix}latest"
if [[ "$previous" != initial ]]; then
  [[ "$previous" =~ ^sha256:[0-9a-f]{64}$ ]]
  payload=localhost/mertensiaos:previous
  sudo bash scripts/verify-release.sh "$repo@$previous" "containers-storage:$payload"
  target=$tag
  args+=(--automatic-update-image "$tag" --upgrade-image "$image"
    --upgrade-public-key "$work/sealed-key.pub" --require-upgrade)
fi
sudo bash scripts/test-iso.sh --build --base-image localhost/mertensiaos:parent \
  --sealed "$work/boot-cert" --sealed-payload "$payload" \
  --graphical-boot --accel kvm --memory-mib 4096 --cpus 2 \
  --target-image "$target" "${args[@]}" \
  --work-dir "$work/sealed-test" --junit "$work/sealed-test/report.xml"
printf 'digest=%s\nprevious=%s\npublic_key=%s\n' "$digest" "$previous" \
  "$(base64 -w0 "$work/sealed-key.pub")" >> "$GITHUB_OUTPUT"
