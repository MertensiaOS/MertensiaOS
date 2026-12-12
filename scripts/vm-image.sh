#!/usr/bin/env bash
# for creating testing/development images for VMs
# requires root
set -euo pipefail

disk_name=mertensiaos.raw
disk_size=12G
bootc_args=()
case "${1:-}" in
  --composefs)
    disk_name=mertensiaos-composefs.raw
    disk_size=16G
    bootc_args=(--composefs-backend --bootloader grub)
    ;;
  --help|-h)
    echo "Usage: sudo bash scripts/vm-image.sh [--composefs]"
    exit 0
    ;;
  "")
    ;;
  *)
    echo "Usage: sudo bash scripts/vm-image.sh [--composefs]" >&2
    exit 2
    ;;
esac
if [ "$#" -gt 1 ]; then
  echo "Usage: sudo bash scripts/vm-image.sh [--composefs]" >&2
  exit 2
fi

if [ "$EUID" -ne 0 ]; then
  echo "!! This script must be run as sudo / with privileges"
  exit 1
fi

BASE_IMAGE="localhost/mertensiaos:base"
DEV_IMAGE="localhost/mertensiaos:dev"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_DIR="$ROOT_DIR/output"
DISK="$OUTPUT_DIR/$disk_name"

echo "> Building base image"
python3 "$ROOT_DIR/scripts/build-inputs.py" build payload "$BASE_IMAGE"

echo "> Building dev image"
podman build -f "$ROOT_DIR/Containerfile.dev" -t "$DEV_IMAGE" "$ROOT_DIR"

mkdir -p "$OUTPUT_DIR"
work="$(mktemp -d "$OUTPUT_DIR/.vm-image.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
truncate -s "$disk_size" "$work/system.raw"

echo "> Installing MertensiaOS to disk image"
podman run --rm \
  --privileged \
  --pid=host \
  --ipc=host \
  --security-opt label=type:unconfined_t \
  -v /dev:/dev \
  -v /var/lib/containers:/var/lib/containers \
  -v "$work:/output" \
  "$DEV_IMAGE" \
    bootc install to-disk \
      --filesystem "ext4" \
      --generic-image \
      --via-loopback \
      --skip-fetch-check \
      "${bootc_args[@]}" \
      /output/system.raw

mv -fT -- "$work/system.raw" "$DISK"
echo "Built $DISK"

