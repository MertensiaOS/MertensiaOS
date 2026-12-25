#!/usr/bin/env bash
# Check the serialized candidate against the exact local image that passed
# composefs hashing. This does not authenticate an arbitrary downloaded archive.
set -euo pipefail
archive=$(realpath -e "${1:?OCI archive required}")
image=${2:?tested local image required}
cert=$(realpath -e "${3:?expected public certificate required}")
pin=${4:?PCR public key fingerprint required}
[[ "$pin" =~ ^[0-9a-f]{64}$ ]]
id=$(podman image inspect --format '{{.Id}}' "$image")
id=${id#sha256:}
[[ "$id" =~ ^[0-9a-f]{64}$ ]]
# The config digest covers the diff IDs of the complete uncompressed layer set.
# Import through containers/image to validate and decompress the archive.
work=$(mktemp -d /var/tmp/mertensia-verify.XXXXXXXX)
container=
cleanup() {
    if [[ -n "$container" ]]; then buildah rm "$container" >/dev/null; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
skopeo copy "oci-archive:$archive" "containers-storage:localhost/mertensiaos:archive-check"
actual=$(podman image inspect --format '{{.Id}}' localhost/mertensiaos:archive-check)
[[ "${actual#sha256:}" == "$id" ]]
container=$(buildah from --pull=never "$id")
root=$(buildah mount "$container")
trust="$root/usr/lib/mertensia/sealed"
openssl x509 -in "$cert" -outform DER | cmp - "$trust/mok.der"
printf '%s  %s\n' "$pin" "$trust/pcr.pem" | sha256sum --check --status
sbverify --cert "$cert" "$root/usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed"
ukis=("$root"/boot/EFI/Linux/*.efi)
[[ ${#ukis[@]} == 1 && -s ${ukis[0]} ]]
TMPDIR="$work" python3 "$(dirname "$0")/../tests/integration/check_signed_uki.py" "${ukis[0]}" "$cert"
