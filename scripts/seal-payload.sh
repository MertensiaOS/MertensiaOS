#!/usr/bin/env bash
# Assemble a development payload from a trusted local, unsplit MertensiaOS image.
set -euo pipefail

if (( $# != 7 )); then
    echo "Usage: $0 BASE_IMAGE OUTPUT_IMAGE STUB SYSTEMD_BOOT CERTIFICATE SECURE_BOOT_KEY PCR_KEY" >&2
    exit 2
fi
base=$1
output=$2
stub=$(realpath -e "$3")
loader=$(realpath -e "$4")
cert=$(realpath -e "$5")
key=$(realpath -e "$6")
pcr=$(realpath -e "$7")
builder="$(dirname "$(realpath "$0")")/build-uki-prototype.py"
if podman image exists "$output"; then
    echo "Choose an unused output image name." >&2
    exit 2
fi
image=$(podman image inspect --format '{{.Id}}' "$base")
store=$(podman info --format '{{.Store.GraphRoot}}')
work=$(mktemp -d "${TMPDIR:-/var/tmp}/mertensia-seal.XXXXXXXX")
mkdir "$work/scratch"
container=
cleanup() {
    if [[ -n "$container" ]]; then buildah rm "$container" >/dev/null; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
container=$(buildah from --pull=never "$image")
root=$(buildah mount "$container")
kernels=("$root"/usr/lib/modules/*/vmlinuz)
if [[ ${#kernels[@]} != 1 || ! -s ${kernels[0]} || -n $(ls -A "$root/boot") ]]; then
    echo "Expected one unsplit kernel and an empty /boot." >&2
    exit 1
fi
version=$(basename "$(dirname "${kernels[0]}")")
[[ -s "$root/usr/lib/modules/$version/initramfs.img" ]]
# Use the payload's bootc version. Never expose signing material to it.
bootc=(podman run --rm --pull=never --network none --entrypoint /usr/bin/bootc)
split=$(mktemp -d "$root/tmp/kernel.XXXXXXXX")
"${bootc[@]}" -v "$root:/target:rw" "$image" \
    container split-kernel-and-rootfs --rootfs /target --output "/target/tmp/${split##*/}"
mv "$split" "$work/kernel"
efi=usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed
mkdir -p "$root/$(dirname "$efi")"
sbsign --key "$key" --cert "$cert" --output "$root/$efi" "$loader"
sbverify --cert "$cert" "$root/$efi"
# bootupd manages the Fedora GRUB layout. It cannot refresh the owner's
# signed systemd-boot binary behind shim on this ESP.
ln -s /dev/null "$root/etc/systemd/system/bootloader-update.service"

# Keep the trust anchors inside the verified root for update continuity.
health="$root/usr/lib/mertensia/python/mertensia/boot_health"
[[ -s "$health/sealed.py" && -s "$health/origin.py" ]] || {
    echo "Rebuild the payload with sealed boot health support before signing." >&2
    exit 1
}
trust="$root/usr/lib/mertensia/sealed"
mkdir -p "$trust"
openssl x509 -in "$cert" -outform DER -out "$trust/mok.der"
openssl pkey -in "$pcr" -pubout -out "$trust/pcr.pem"
# Keep the existing health unit dependencies, replacing its GRUB-only runner.
units="$root/usr/lib/systemd/system"
# Fedora conditions both halves of the update timer on an OSTree boot.
# Replace only that condition, leaving all other vendor restrictions intact.
for unit in bootc-fetch-apply-updates.{service,timer} bootc-status-updated.target; do
    sed -i 's|^ConditionPathExists=/run/ostree-booted$|ConditionPathExists=/usr/lib/mertensia/sealed/mok.der|' "$units/$unit"
done
mkdir -p "$units/greenboot-healthcheck.service.d"
cat > "$units/greenboot-healthcheck.service.d/90-sealed.conf" <<'UNIT'
[Service]
ExecStart=
ExecStart=/usr/libexec/mertensia-boot-health sealed
TimeoutStartSec=240s
UNIT
# Fedora's init_t cannot rename entries on the FAT ESP. Run the native
# confirmation tool inside the health service and propagate failures.
test -x "$root/usr/lib/systemd/systemd-bless-boot"
ln -s /dev/null "$root/etc/systemd/system/systemd-bless-boot.service"
mkdir -p "$units/boot-complete.target.d"
printf '[Unit]\nRequires=greenboot-healthcheck.service\nAfter=greenboot-healthcheck.service\n' > "$units/boot-complete.target.d/90-sealed.conf"
mkdir -p "$units/bootc-finalize-staged.service.d"
cat > "$units/bootc-finalize-staged.service.d/90-mertensia-trial.conf" <<'UNIT'
[Service]
ExecStop=
ExecStop=/usr/bin/test ! -e /run/mertensia-boot-trial-incomplete
ExecStop=/usr/bin/bootc composefs-finalize-staged
UNIT
for name in greenboot-set-rollback-trigger systemd-boot-update; do
    ln -sfn /dev/null "$root/etc/systemd/system/$name.service"
done

digest() {
    # The storage transport needs a writable lock and a private overlay mount.
    "${bootc[@]}" --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
        -v "$work/scratch:/tmp" -v "$work/scratch:/var/tmp" \
        -v "$store:/var/lib/containers/storage" "$image" \
        container compute-composefs-digest-from-storage --erofs-version v1 "$1"
}
# Serialize before hashing so the signed metadata matches the OCI layers.
mkdir -p "$root/boot/EFI/Linux"
buildah commit --quiet --iidfile "$work/base" "$container" >/dev/null
buildah rm "$container" >/dev/null
container=$(buildah from --pull=never "$(<"$work/base")")
root=$(buildah mount "$container")
hash=$(digest "$(<"$work/base")")
[[ $hash =~ ^[0-9a-f]{128}$ ]]
cmdline="root=gpt-auto rw"
if [[ ${MERTENSIA_TEST_SERIAL:-0} == 1 ]]; then
    cmdline+=" console=tty0 console=ttyS0,115200n8 rd.plymouth=0 plymouth.enable=0"
else
    cmdline+=" quiet rhgb"
fi
printf '%s composefs.digest=v1-sha512-12:%s\n' "$cmdline" "$hash" > "$work/cmdline"
python3 "$builder" --require-fs-verity --stub "$stub" \
    --kernel "$work/kernel/$version/vmlinuz" --initramfs "$work/kernel/$version/initramfs.img" \
    --cmdline "$work/cmdline" --os-release "$root/usr/lib/os-release" \
    --secure-boot-certificate "$cert" --secure-boot-key "$key" --pcr-key "$pcr" \
    --output "$work/signed"
uki="boot/EFI/Linux/$version.efi"
install -Dm644 "$work/signed/mertensiaos.efi" "$root/$uki"
buildah config --label io.github.mertensiaos.boot-layout=sealed-composefs \
    --label "io.github.mertensiaos.pcr-public-sha256=$(sha256sum "$root/usr/lib/mertensia/sealed/pcr.pem" | cut -d' ' -f1)" \
    --label "io.github.mertensiaos.mok-certificate=$(base64 -w0 "$work/signed/mertensia-mok.der")" "$container"
buildah commit --quiet --iidfile "$work/id" "$container" >/dev/null
buildah rm "$container" >/dev/null
container=$(buildah from --pull=never "$(<"$work/id")")
root=$(buildah mount "$container")
# Check the serialized image, including metadata changes from the layer round trip.
cmp "$root/$uki" "$work/signed/mertensiaos.efi"
sbverify --cert "$cert" "$root/$efi"
final_hash=$(digest "$(<"$work/id")")
if [[ $final_hash != "$hash" ]]; then
    echo "Committed root differs from the signed composefs digest." >&2
    exit 1
fi
podman tag "$(<"$work/id")" "$output"
openssl x509 -in "$cert" -noout -fingerprint -sha256
echo "Sealed $output with composefs digest $hash"
