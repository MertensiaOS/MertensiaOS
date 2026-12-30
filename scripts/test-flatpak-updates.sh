#!/usr/bin/env bash
# All app installations occur inside a disposable container, with no host mounts.
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${1:?Usage: test-flatpak-updates.sh LOCAL_PAYLOAD_IMAGE}"
TEST_IMAGE=localhost/mertensiaos:flatpak-update-tests
podman build --build-arg "BASE_IMAGE=$IMAGE" -f "$ROOT_DIR/tests/flatpak/Containerfile" -t "$TEST_IMAGE" "$ROOT_DIR"
podman run --rm --network none "$TEST_IMAGE"
podman run --rm --network none --entrypoint /usr/bin/python3 "$TEST_IMAGE" \
  /usr/share/mertensia-flatpak-tests/check_desktop_activation.py
podman run --rm --network none --user 65534:65534 \
  --tmpfs /var/lib/mertensia:rw,nosuid,nodev,mode=1777 \
  --tmpfs /var/home:rw,nosuid,nodev,mode=1777,size=64m \
  --entrypoint dbus-run-session "$TEST_IMAGE" -- /usr/bin/python3 \
  /usr/share/mertensia-flatpak-tests/check_notifications.py
