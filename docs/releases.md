# Releases and updates

Lock changes on `main` trigger independent GNOME and Plasma releases. Each
edition must pass its own checks. GNOME uses `testing` and `latest`. Plasma uses
`plasma-testing` and `plasma-latest`. Retry a failed edition with a fresh run if
its baseline has advanced.

## Trust and credentials

For experimental verified boot, see [boot signing](boot-signing.md).

The release job requests a GitHub OIDC token with `id-token: write`. Cosign uses
it to get a short-lived certificate from Sigstore's Fulcio service and logs the
signature in Rekor. The expected issuer is
`https://token.actions.githubusercontent.com`. The trusted workflow identity is
`https://github.com/MertensiaOS/MertensiaOS/.github/workflows/release.yml@refs/heads/main`.
Cosign needs no repository signing secret. Restrict the `release` environment to
`main` and require review of changes to the workflow.

The payload ships a Fedora® Skopeo build with support for matching the Fulcio
Build Signer URI. Its policy at `/etc/containers/mertensia-bootc-policy.json`
trusts that workflow only for `ghcr.io/mertensiaos/mertensiaos`, using the
checked-in Fulcio root, Fulcio issuing intermediate and Rekor public key from
the
[public Sigstore trust root](https://github.com/sigstore/root-signing/blob/main/targets/trusted_root.json).
It rejects other registry pulls. The ordinary Podman policy rejects registry
pulls by default and allows the local container store for development.

Cosign 3.1.4 writes container signatures as legacy Sigstore attachments with
Rekor v1 timestamps so Skopeo can verify them during bootc pulls. These
attachments can omit the issuing certificate, so the local Fulcio bundle
includes it. The ISO checksum file uses a Sigstore bundle. See the
[Sigstore CI signing guide](https://docs.sigstore.dev/quickstart/quickstart-ci/)
and the
[Skopeo verifier backport](https://github.com/podman-container-tools/container-libs/pull/625).

Allow the workflow's `GITHUB_TOKEN` to write packages. Both the official GHCR
package and `mertensiaos-integration` must be publicly readable by
unauthenticated clients. GHCR makes new packages private by default, so set
visibility when provisioning the packages. The integration package contains
instrumented test images. Apply a retention policy to its unique `run-*` tags.

## Corresponding source and release evidence

Production builds publish a project archive, build lock, package source
inventory, license notices and SBOMs. The [source guide](release-sources.md)
explains how to collect upstream source files separately.

Use a clean checkout of the build commit and trusted final images in the rootful
Podman store. Set `VERSION` to the full release tag, including any desktop
prefix. Run these checks with Python 3.11+, Git, Bash and Skopeo.

```sh
out="$(mktemp -d)"
image=localhost/mertensiaos:release
args=(--desktop gnome --version "$VERSION" --image "$image")
sudo -n python3 scripts/audit-distribution.py "$image"
sudo -n python3 scripts/release-sources.py "${args[@]}" --output "$out/sources"
sudo -n python3 scripts/release-sbom.py "${args[@]}" --output "$out/sbom"
sudo -n /usr/bin/python3 scripts/export-release-notices.py "$image" "$out/payload-notices"
```

For Plasma use `--desktop plasma` and its full version. For an ISO use
`--image localhost/mertensiaos:iso-sha256-HEX` with the actual production digest
hex and add `--installer-image localhost/mertensiaos:installer` or
`localhost/mertensiaos:plasma-installer` to both generators. Audit and export
notices for the live image too. For a staged refresh use the exact
`lock-REVISION` and refresh images in the workflow. Development `--check-only`
inventories omit the source archive and build lock.

### Retrieve signed evidence

Keep `evidence-*` tags outside fixture cleanup. Set `VERSION`, `RUN_ID` and
`RUN_ATTEMPT` from the successful workflow. Choose the matching stage and
desktop below. Set `EVIDENCE_DIGEST` from the release record or signed installer
`EVIDENCE` and check it against the registry before copying.

```sh
repo=ghcr.io/mertensiaos/mertensiaos-integration
stage=payload
desktop=gnome
key=$(printf '%s' "$VERSION" | sha256sum | cut -d' ' -f1)
tag="evidence-$stage-$desktop-$key-${RUN_ID:?}-${RUN_ATTEMPT:?}"
skopeo inspect --no-creds --no-tags "docker://$repo:$tag"
# Compare the digest with the release record or signed installer EVIDENCE.
ref="$repo@$EVIDENCE_DIGEST"
store=$(mktemp -d)
skopeo copy --src-no-creds "docker://$ref" "oci:$store:verified"
id=$(podman pull --quiet "oci:$store:verified")
cid=$(podman create --entrypoint /unused "$id")
podman cp "$cid:/evidence/$desktop-$VERSION" ./release-evidence
podman rm "$cid"
bash scripts/verify-release.sh --checksums release-evidence/SHA256SUMS
(cd release-evidence && sha256sum --check SHA256SUMS)
```

Check `subject.txt` against the desktop, version, lock and tested digest. Retain
the archive, lock, SBOMs, checksums and notices with the release. Use
`sources/sources.json` to locate upstream sources. Publish required notices and
source links alongside downloads. If publishing fails after evidence is signed,
preserve the evidence and retry with a fresh version.

### Review the software bill of materials

Each `*.cdx.json` covers one final container. Retain both payload and installer
documents for an ISO. Validate them against the
[CycloneDX 1.6 schema](https://github.com/CycloneDX/specification/blob/1.6/schema/bom-1.6.schema.json)
and its sibling schemas. Check image IDs, revision and lock against the release
record. Local and registry manifest digests can differ.

- The inventory covers installed RPMs, declared bundled components and selected
  file hashes. It excludes historical layers, generated ISO structures, nested
  initramfs contents and later downloads.
- RPM license strings are declarations, not verified SPDX expressions. Review
  missing suppliers, bundled licenses and unresolved file notices. Installed
  notices live under `/usr/share/licenses/mertensiaos/`.
- Never publish output from a failed scan. Review
  [component licenses](../THIRD_PARTY.md) separately before distribution.

## Upstream changes

**Check upstream build inputs** runs every four hours or on demand from `main`.
Review `upstream-input-report` for changes to the
[build-input lock](building.md#build-input-lock) and unresolved Fedora security
advisories. Rerun once mirrors have the fixes. The workflow maintains one
refresh PR and labels security fixes. Dependabot handles Actions updates.

Install a private GitHub App on this repository with **Contents**, **Pull
requests** and **Issues** write access. Store its App ID as the Actions variable
`DEPENDENCY_REFRESH_APP_ID` and its private key as the Actions secret
`DEPENDENCY_REFRESH_APP_PRIVATE_KEY`. The workflow uses `GITHUB_TOKEN` to write
the RPM bundle and a short-lived app installation token to update the refresh
PR.

Enable squash auto-merge and require the source and payload checks on `main`.
Keep the refresh app subject to those rules. The workflow verifies the signed
refresh commit and checks that CI and ISO smoke tests started for that revision
before requesting auto-merge. CI and the auto-merge step both check that the
refresh only modifies regular files at `build-inputs/lock.json` and
`build-inputs/config.json`. A mode change, rename or extra path fails the check.
If the base advances, regenerate the refresh against the new revision.

## Automated publication

Merging a changed lock generates a candidate for each edition automatically. To
build a single candidate manually, dispatch **Publish signed release** from
`main` and select the edition. You can override the version with an unused OCI
tag. The default version includes the OS version, UTC date, workflow run number
and attempt.

1. Build the locked payload, rechunk it with the pinned Chunkah image and
   require CI for the same commit. Run the
   [installation, signed upgrade and recovery tests](testing.md) on disposable
   fixtures.
1. Sign the candidate with a disposable key in the integration repository. Test
   the exact digest through upgrade and rollback from the signed baseline. Use
   signed `testing` only when `latest` is absent. Signature or registry errors
   stop publication.
1. The publication job verifies the tested digest and key, copies the same
   digest to production and signs it with the release workflow identity. Only
   this job receives production signing credentials.
1. Build any requested ISO, then advance the testing and stable tags in that
   order. Check release order and baseline before promotion. A failed run can
   leave a candidate or version tag without advancing the channels.

### Rechunk a payload locally

Run in the source image's Podman store with Skopeo, the payload validation
dependencies and space for a temporary OCI layout. For rootful builds use
`sudo`.

```sh
sudo bash scripts/rechunk-image.sh localhost/mertensiaos:base localhost/mertensiaos:rechunked
```

Rechunking changes the digest. Test, publish and sign the resulting image.
Development builds normally keep their cached layers.

### Publish an installer

Installed systems receive bootc updates directly from the registry. Routine
releases still build disposable installer media for VM tests. To also produce a
distributable installer, dispatch **Publish signed release** from `main` with
`build_iso` enabled. The installer targets `latest` or `plasma-latest` by
edition. The workflow saves the ISO, metadata, evidence reference and signed
checksums as artifacts for 30 days. Save these files together for long-term
distribution.

## Verification

Install Cosign 3.1.4 and Python 3. Verify a payload by its actual digest:

```sh
bash scripts/verify-release.sh ghcr.io/mertensiaos/mertensiaos@sha256:REPLACE_WITH_64_HEX_DIGEST
```

This verifies the Cosign signature against the release workflow identity. The
publisher also checks the digest using the Skopeo verifier shipped in the OS
before moving the channel. Production ISO builds verify the signature and then
import the same immutable digest into local container storage.

For a downloaded ISO, use the verifier from a trusted project checkout. From the
directory containing the installer, metadata, checksums and signature bundle,
pass the checksum file to the script, then verify the ISO bytes:

```sh
bash /path/to/trusted/checkout/scripts/verify-release.sh --checksums SHA256SUMS
sha256sum --check SHA256SUMS
```

## Upgrade and rollback

Installations that trust the previous Cosign public key need a transition image
that contains the new bootc policy and carries both signatures. Before promoting
a keyless-only release to a channel used by these installations, publish and
verify a dual-signed transition digest and let users boot into it. Keep that
digest available for older deployments that return via rollback. If the previous
signing key is unavailable, reinstall from a verified keyless ISO after backing
up user data.

On an installed production system:

```sh
sudo bootc status
sudo bootc upgrade --check
sudo bootc upgrade
sudo systemctl reboot
```

For automatic staging, timer settings and manual rollback, see the
[update reference](update-reference.md#after-recovery-or-manual-rollback). If
the deployment cannot boot, select the previous one in the boot menu and follow
the [recovery guide](recovery.md). Rollback preserves changes to `/var` and
encrypted homes.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
