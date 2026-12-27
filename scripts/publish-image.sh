#!/usr/bin/env bash
# Publish a candidate for testing, or publish the exact digest that passed testing.
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
candidate=false
sealed=false
if [[ "${1:-}" == --sealed ]]; then
  sealed=true
  shift
fi
if [[ "${1:-}" == --candidate ]]; then
  candidate=true
  shift
fi
LOCAL_IMAGE="${1:?Usage: publish-image.sh [--candidate] LOCAL_IMAGE VERSION [TESTED_DIGEST]}"
VERSION="${2:?Supply an immutable version such as 45.20261005.1}"
source "$ROOT_DIR/scripts/release-identity.sh"
REPOSITORY="$RELEASE_REPOSITORY"
TESTED_DIGEST="${3:-}"
if "$candidate"; then
  [[ $# -eq 2 ]] || exit 2
  REPOSITORY="$RELEASE_REPOSITORY-integration"
elif [[ $# -ne 3 || ! "$TESTED_DIGEST" =~ ^sha256:[a-f0-9]{64}$ ]]; then
  echo "Production signing requires the exact tested candidate digest" >&2
  exit 2
fi
signing_args=()
if "$candidate" && [[ -n "${MERTENSIA_TEST_SIGNING_KEY:-}" ]]; then
  [[ -r "$MERTENSIA_TEST_SIGNING_KEY" && -r "${MERTENSIA_TEST_PUBLIC_KEY:-}" ]] || exit 2
  signing_args=(--key "$MERTENSIA_TEST_SIGNING_KEY" --tlog-upload=false)
elif [[ "${GITHUB_WORKFLOW_REF:-}" != "${WORKFLOW_IDENTITY#https://github.com/}" ||
        -z "${ACTIONS_ID_TOKEN_REQUEST_TOKEN:-}" || -z "${ACTIONS_ID_TOKEN_REQUEST_URL:-}" ]]; then
  echo "Release publishing requires OIDC from the trusted GitHub Actions workflow" >&2
  exit 2
fi
if "$sealed"; then
  [[ "$VERSION" != parent-* && "$candidate" == false ]]
fi
if [[ ! "$VERSION" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ || "$VERSION" == latest || "$VERSION" == testing || "$VERSION" == plasma-latest || "$VERSION" == plasma-testing ]]; then
  echo "Expected an immutable version tag" >&2
  exit 2
fi
for command in podman cosign skopeo python3; do
  command -v "$command" >/dev/null || { echo "Missing dependency: $command" >&2; exit 2; }
done
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# Existing versions are never overwritten. Errors other than manifest absence fail closed.
if skopeo inspect "docker://$REPOSITORY:$VERSION" >"$WORK/existing.json" 2>"$WORK/inspect-error"; then
  echo "Version $VERSION already exists; choose a new version" >&2
  exit 2
else
  INSPECT_ERROR="$(cat "$WORK/inspect-error")"
  if [[ ! "${INSPECT_ERROR,,}" =~ manifest[[:space:]_]unknown|name[[:space:]_]unknown ]]; then
    cat "$WORK/inspect-error" >&2
    exit 1
  fi
fi
# Pin the local image used for validation and as the installed verifier.
LOCAL_IMAGE_ID="$(podman image inspect --format '{{.Id}}' "$LOCAL_IMAGE")"
LOCAL_IMAGE_ID="${LOCAL_IMAGE_ID#sha256:}"
[[ "$LOCAL_IMAGE_ID" =~ ^[a-f0-9]{64}$ ]] || { echo "Podman returned an invalid local image ID" >&2; exit 1; }
if "$sealed"; then
  [[ $(podman image inspect --format '{{index .Config.Labels "io.github.mertensiaos.boot-layout"}}' "$LOCAL_IMAGE_ID") == sealed-composefs ]]
fi
bash "$ROOT_DIR/scripts/validate-image.sh" "$LOCAL_IMAGE_ID"
if "$candidate"; then
  podman push --digestfile "$WORK/digest" "$LOCAL_IMAGE_ID" "docker://$REPOSITORY:$VERSION"
  DIGEST="$(cat "$WORK/digest")"
  [[ "$DIGEST" =~ ^sha256:[a-f0-9]{64}$ ]] || { echo "Registry returned an invalid digest" >&2; exit 1; }
else
  DIGEST="$TESTED_DIGEST"
  # The verifier copies the tested manifest by digest with --preserve-digests
  # and --remove-signatures. Sign for production only after that copy succeeds.
  bash "$ROOT_DIR/scripts/verify-release.sh" --fixture "$RELEASE_REPOSITORY-integration@$DIGEST" \
    "docker://$REPOSITORY:$VERSION"
fi
IMAGE="$REPOSITORY@$DIGEST"
# containers/image consumes the traditional .sig attachments, not Cosign v3 bundles.
cosign sign --yes --new-bundle-format=false --use-signing-config=false "${signing_args[@]}" "$IMAGE"
if "$candidate"; then
  bash "$ROOT_DIR/scripts/verify-release.sh" --fixture "$IMAGE"
else
  # Exercise the installed verifier with an anonymous pull before moving the tag.
  podman run --rm --entrypoint /usr/bin/skopeo "$LOCAL_IMAGE_ID" copy \
    --src-no-creds --preserve-digests --remove-signatures "docker://$IMAGE" oci:/var/tmp/mertensia-verified:verified >/dev/null
  bash "$ROOT_DIR/scripts/verify-release.sh" "$IMAGE"
fi
printf 'Published %s as %s\n' "$IMAGE" "$VERSION"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  printf 'image=%s\ndigest=%s\n' "$IMAGE" "$DIGEST" >>"$GITHUB_OUTPUT"
fi
