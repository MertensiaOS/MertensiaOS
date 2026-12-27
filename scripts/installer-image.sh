#!/usr/bin/env bash
# for building the installer container
# requires root
set -euo pipefail

if [ "$EUID" -ne 0 ]; then
  echo "!! This script must be run as sudo / with privileges"
  exit 1
fi

BUILD_MODE="${MERTENSIA_BUILD_MODE:-development}"
BOOT_LAYOUT="${MERTENSIA_BOOT_LAYOUT:-auto}"
BUILD_JOBS="${MERTENSIA_BUILD_JOBS:-4}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

source "$ROOT_DIR/scripts/installer-payload.sh"
installer_images
case "$BUILD_MODE" in
  development)
    TARGET_IMAGE="${MERTENSIA_TARGET_IMAGE:-$BASE_IMAGE}"
    ;;
  production)
    TARGET_IMAGE="${MERTENSIA_TARGET_IMAGE:-ghcr.io/mertensiaos/mertensiaos:${edition}latest}"
    if [[ ! "$TARGET_IMAGE" =~ ^ghcr\.io/mertensiaos/mertensiaos(:[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}|@sha256:[a-f0-9]{64})$ ]]; then
      echo "Production target must use the official MertensiaOS repository" >&2
      exit 2
    fi
    ;;
  *)
    echo "MERTENSIA_BUILD_MODE must be 'development' or 'production'" >&2
    exit 2
    ;;
esac
PAYLOAD_REF="$(installer_payload_ref "$BUILD_MODE" "$BASE_IMAGE")"
INSTALLER_PARENT="${MERTENSIA_INSTALLER_BASE_IMAGE:-$PAYLOAD_REF}"
if [[ "$BUILD_MODE" == production ]]; then
  echo "> Verifying and importing the signed production payload"
  bash "$ROOT_DIR/scripts/verify-release.sh" "$BASE_IMAGE" "containers-storage:$PAYLOAD_REF"
  if [[ "$INSTALLER_PARENT" != "$PAYLOAD_REF" ]]; then
    parent_source="$INSTALLER_PARENT"
    INSTALLER_PARENT="$(installer_payload_ref production "$parent_source")"
    bash "$ROOT_DIR/scripts/verify-release.sh" "$parent_source" "containers-storage:$INSTALLER_PARENT"
  fi
elif [[ "$BOOT_LAYOUT" != sealed-composefs && -z "${MERTENSIA_INSTALLER_BASE_IMAGE:-}" && "${MERTENSIA_SKIP_BASE_BUILD:-0}" != 1 ]]; then
  echo "> Building payload image: $BASE_IMAGE"
  payload_start=$SECONDS
  kind=payload
  if [[ -n "$edition" ]]; then kind=plasma; fi
  python3 "$ROOT_DIR/scripts/build-inputs.py" build "$kind" "$BASE_IMAGE" --jobs "$BUILD_JOBS"
  echo "> Payload build: $((SECONDS - payload_start))s"
fi

# Select the installer layout from the imported image, never from a mutable
# remote tag. Reject a mismatched explicit override before assembling media.
layout=$(podman image inspect --format '{{index .Config.Labels "io.github.mertensiaos.boot-layout"}}' "$PAYLOAD_REF")
case "$layout" in
  ''|'<no value>'|ostree) layout=ostree ;;
  sealed-composefs)
    if [[ "$INSTALLER_PARENT" == "$PAYLOAD_REF" ]]; then
      echo "A sealed payload requires a separate unsplit MERTENSIA_INSTALLER_BASE_IMAGE." >&2
      exit 2
    fi
    if [[ "$BUILD_MODE" == production && "$TARGET_IMAGE" != "ghcr.io/mertensiaos/mertensiaos:${edition}latest" ]]; then
      echo "Set MERTENSIA_TARGET_IMAGE to a verified sealed channel before building production media." >&2
      exit 2
    fi
    ;;
  *) echo "Unsupported payload boot layout" >&2; exit 2 ;;
esac
if [[ "$BOOT_LAYOUT" != auto && "$BOOT_LAYOUT" != "$layout" ]]; then
  echo "Requested boot layout does not match the payload" >&2
  exit 2
fi
if [[ "$BUILD_MODE" == production && "$layout" != sealed-composefs ]]; then
  echo "Production media requires an authenticated sealed payload." >&2
  exit 2
fi
BOOT_LAYOUT=$layout

if [[ -n "$edition" || "$BUILD_MODE" == production ]]; then
  desktop=$(podman image inspect --format '{{index .Config.Labels "io.github.mertensiaos.desktop"}}' "$PAYLOAD_REF")
  if [[ -n "$edition" && "$desktop" != plasma || -z "$edition" && "$desktop" == plasma ]]; then
    echo "Payload does not match the requested desktop" >&2
    exit 2
  fi
fi

echo "> Building installer image"
installer_start=$SECONDS
python3 "$ROOT_DIR/scripts/build-inputs.py" build installer "$INSTALLER_IMAGE" \
  --jobs "$BUILD_JOBS" --parent "$INSTALLER_PARENT" --source "$PAYLOAD_REF" \
  --target "$TARGET_IMAGE" --mode "$BUILD_MODE" --boot-layout "$BOOT_LAYOUT"
python3 "$ROOT_DIR/scripts/audit-distribution.py" "$PAYLOAD_REF" "$INSTALLER_IMAGE"
echo "> Installer build: $((SECONDS - installer_start))s"

echo "Done!"
