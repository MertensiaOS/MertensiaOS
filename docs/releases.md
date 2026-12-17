# Releases and updates

## Plasma releases

Lock changes on `main` trigger signed releases for both GNOME and Plasma.
Each edition must pass its own acceptance gates. GNOME waits for the Plasma
publication job to finish so the first Plasma promotion can use the verified
GNOME baseline before that channel advances. If either edition fails, the
other can still publish. Dispatch a fresh run to retry an edition after
its baseline has advanced.
Later Plasma releases use the previous Plasma release as their baseline.
Plasma uses `plasma-testing` and `plasma-latest` in the same trusted repository.
For signed Plasma installation media, select `plasma` in **Publish signed
release** on `main` and enable `build_iso`. The release artifact contains
`mertensiaos-plasma-installer.iso` and the same verification files as GNOME.

## Trust and credentials

The release job requests a GitHub OIDC token with `id-token: write`. Cosign
uses it to get a short-lived certificate from Sigstore's Fulcio service and
logs the signature in Rekor. The expected issuer is
`https://token.actions.githubusercontent.com`. The trusted workflow identity is
`https://github.com/MertensiaOS/MertensiaOS/.github/workflows/release.yml@refs/heads/main`.
The workflow needs no repository signing secret. Restrict the `release`
environment to `main` and require review of changes to the workflow.

The payload ships a Fedora® Skopeo build with support for matching the Fulcio
Build Signer URI. Its policy at `/etc/containers/mertensia-bootc-policy.json`
trusts that workflow only for `ghcr.io/mertensiaos/mertensiaos`, using the
checked-in Fulcio root, Fulcio issuing intermediate and Rekor public key from the
[public Sigstore trust root](https://github.com/sigstore/root-signing/blob/main/targets/trusted_root.json).
It rejects other registry pulls. The ordinary Podman policy rejects registry
pulls by default and allows the local container store for development.

Cosign 3.1.4 writes container signatures as legacy Sigstore attachments with
Rekor v1 timestamps so Skopeo can verify them during bootc pulls. These
attachments can omit the issuing certificate, so the local Fulcio bundle
includes it. The ISO checksum file uses a Sigstore bundle.
See the [Sigstore CI signing guide](https://docs.sigstore.dev/quickstart/quickstart-ci/)
and the [Skopeo verifier backport](https://github.com/podman-container-tools/container-libs/pull/625).

Allow the workflow's `GITHUB_TOKEN` to write packages. Both the official
GHCR package and `mertensiaos-integration` must be publicly readable by
unauthenticated clients. GHCR makes new packages private by default, so set
visibility when provisioning the packages. The integration package contains
instrumented test images. Apply a retention policy to its unique `run-*` tags.

## Public artifact audit and recovery

On 15 December 2026 (New Zealand time), anonymous GET requests to the
[production registry](https://ghcr.io/v2/mertensiaos/mertensiaos/tags/list)
and [integration registry](https://ghcr.io/v2/mertensiaos/mertensiaos-integration/tags/list)
found 22 production version tags, 18 candidates, 100 run fixtures and
23 retained RPM bundles. All four channel manifest requests returned HTTP
404. Both GNOME channels returned `MANIFEST_UNKNOWN`. No Plasma production
version was listed. This snapshot says nothing about why tags were absent.

| Public manifest | SHA-256 | Evidence |
| --- | --- | --- |
| `45.20261213.33.1` | `64f830d9ada098fff703b51b7b9cc0e8af33c99af89cf96f7c1b7796174af23a` | Direct layer scan |
| `candidate-49213236971-1-plasma` | `70d36f264178b74573c5d89c4c617953131c061f125c3f3e349f91ce3df583fd` | Direct layer scan |
| `candidate-49213236971-1-gnome` | `46529f2aac100d2bde418915412d9b65c5f926df97fa32050a26bba2c10aa99e` | Both GNOME layers matched. The same digest returned 404 in production |
| `run-49213236971-1-gnome-none` | `2198b0f8d9fa50dec20acd8f738cf52dabc0323ce712029cf900d133cd3dee75` | Both GNOME layers matched |
| `lock-5549829…` | `3e62f2b148e2b0728e84edc26c966a42b1c61dd691f8e4a7dbcd5fe4e336b83e` | Earlier RPM scan matched |
| `lock-241dd01…` | `f7ac1fc5e724aec6c208f7b8ef2a31a78b72bf3778880bbaa606d92518857711` | Same payload-core RPM layer |

The two directly scanned manifests contain `usr/share/fedora-logos/fedora_logo.svg`
and `usr/lib64/libopenh264.so.2.6.0` in hash-verified blobs. Four production
versions, seven candidates and 24 fixtures referenced both observed layers for
their edition. Another two versions, two candidates and six fixtures matched
one. The two bundles reference the previously scanned layer containing
`fedora-logos-42.0.1-6.fc45.noarch.rpm` and `openh264-2.6.0-3.fc45.x86_64.rpm`.
The older scan also identified OpenH264 in a build dependency transaction.
These are distributed layer paths. They don't establish the final merged
filesystem, signature validity, browser internals or legal status. Unmatched
layers, other tags and unlisted digests remain inconclusive.

The [Releases API](https://api.github.com/repos/MertensiaOS/MertensiaOS/releases)
returned an empty list. Among 363 [Actions artifact records](https://api.github.com/repos/MertensiaOS/MertensiaOS/actions/artifacts),
12 were named `mertensiaos-plasma-development` and one
`mertensiaos-45.20261124.9.1`. All 13 anonymous archive requests returned
401. Their contents, embedded notices and actual download access for signed-in
users remain unverified. No corresponding source set, SBOM or separate notice
archive was identifiable from these listings. Other hosting locations and
artifacts with unrelated names were outside this check.

Repeat from the repository root with Python 3.11+ and Requests. Keep the JSON
even on a nonzero exit. The script reports lookup and scan errors, including
missing channels, separately from digest matches. An exit of zero means the
requested lookups completed. It does not certify any image.

```sh
python3 scripts/audit-public.py scripts/public-layer-observations.txt \
  --scan-tag 45.20261213.33.1 --scan-tag candidate-49213236971-1-plasma \
  > /tmp/mertensia-public.json
```

The [observations](../scripts/public-layer-observations.txt) map immutable
layer hashes to paths. Omit the file for fresh scans only. Repeat `--scan-tag`
with full tag names. The scanner reads selected Chunkah package layers or
all layers of an explicitly selected `lock-*` bundle, with a 1 GiB limit per
compressed blob. It never executes or installs public content. Review errors,
new package layouts and unrecognized files separately.

### Replacement procedure

1. Pause new distribution of affected builds. Preserve manifests, signatures,
   anonymous results, original inputs, installer checksums, source and notices.
   Inventory mirrors and downloads with their operators. Preserve the existing
   baselines and rollback paths. Do not delete, hide, overwrite or redirect
   older digests as a cleanup shortcut.
2. Resolve `python3 scripts/release-channel.py baseline --desktop gnome` and
   repeat for Plasma. If both GNOME channels are missing, **stop promotion and
   refresh**. Recover the last accepted signed digest from independent release
   records and client deployment history. Verify the production identity and
   anonymous pull by digest, then confirm installation, upgrade and rollback
   in an isolated VM. A candidate signature, a version number or a surviving
   signature tag does not establish the prior stable baseline. If a channel
   needs restoration, require a separately authorized recovery plan that
   accounts for affected content and existing users. If no safe baseline can
   be restored, design and review a migration before resuming. Never bypass
   the gate or initialize a channel from an arbitrary older image.
3. Keep the staged `bundle: local` lock and refreshed development ISOs for
   local verification only. Disregard older local ISO output for release.
   Refresh both desktops and the installer from reviewed inputs, verify the
   source mirror below and run the protected refresh workflow. Only its
   verified anonymous bundle readback and reviewed digest-pinned lock can
   unlock production builds. Keep the published draft's input revision and
   resulting registry digest together.
4. Build fresh versions through the normal acceptance, signing and promotion
   gates. Verify both editions' recovery paths and anonymous evidence access.
   Rebuild installers from those exact signed digests, check embedded payload
   and live image against the new lock, boot and install on disposable disks,
   and distribute signed checksums and source instructions together.
5. Recheck each historical digest against its own original lock and sources.
   Recover missing files and notices separately for each build. Record unresolved
   redistribution questions for rights review. Evaluate any later retirement
   separately with upgrade, rollback, retention and downstream dependencies
   documented. Re-run the public audit after authorized changes.

## Corresponding source and release evidence

Before any binary push, prepare the [verified source mirror](release-sources.md)
for the union of both editions, installer and retained build dependencies.
Set repository Actions variables `SOURCE_BASE_URL` to its immutable public
HTTPS directory and `SOURCE_INDEX_SHA256` to the independently reviewed
lowercase SHA-256 of its flat `SHA256SUMS`. No credentials, signed query URLs
or expiration dates belong there. Keep every previous directory available.
A changed input set may need a new mirror and a new workflow run.

The workflows need Python 3.11+, Git, rootful Podman overlay storage,
Skopeo, RPM tools including rpmkeys and rpm2cpio, GNU cpio, python3-brotli,
coreutils, Bash and the pinned Cosign release. Budget disk and bandwidth
for four concurrent source downloads, vendor archives and evidence readback.
From a clean checkout of the build commit, for an existing local production
image and unused external output directory, reproduce the checks with

```sh
out="$(mktemp -d)"
image=localhost/mertensiaos:release
args=(--desktop gnome --version "$VERSION" --image "$image")
sudo -n python3 scripts/audit-distribution.py "$image"
sudo -n python3 scripts/release-sources.py "${args[@]}" --output "$out/sources"
sudo -n python3 scripts/release-sbom.py "${args[@]}" --output "$out/sbom"
sudo -n /usr/bin/python3 scripts/export-release-notices.py "$image" "$out/payload-notices"
sudo -n python3 scripts/check-public-sources.py --directory "$out/sources" \
  --image "$image" --base "$SOURCE_BASE_URL" --sha256 "$SOURCE_INDEX_SHA256"
```

For Plasma use `--desktop plasma` and its full version. For an ISO use
`--image localhost/mertensiaos:iso-sha256-HEX` with the actual production
digest hex and add `--installer-image localhost/mertensiaos:installer` or
`localhost/mertensiaos:plasma-installer` to both generators. Audit and export
notices for the live image too. For a staged refresh use the exact
`lock-REVISION` and refresh images in the workflow, with `--retention` on
the public source check only. Development `--check-only` inventories cannot
pass this gate.

Each fixture, candidate, production payload, installer and lock edition
gets its own scratch evidence image in `ghcr.io/mertensiaos/mertensiaos-integration`.
Keep `evidence-*` outside fixture cleanup. The workflow records its digest
in the run summary. For a known version, locate the evidence as follows.
Use the full binary tag as `VERSION`, including any desktop prefix, and
choose `fixture`, `candidate`, `payload`, `installer` or `lock` as appropriate.
For lock, payload and installer evidence, set RUN_ID and RUN_ATTEMPT to the
values from the successful workflow run. Each retry preserves earlier evidence.

```sh
repo=ghcr.io/mertensiaos/mertensiaos-integration
stage=payload
desktop=gnome
key=$(printf '%s' "$VERSION" | sha256sum | cut -d' ' -f1)
tag="evidence-$stage-$desktop-$key"
case "$stage" in
  lock|payload|installer) tag="$tag-${RUN_ID:?}-${RUN_ATTEMPT:?}" ;;
esac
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

Only production payload and installer evidence has the protected workflow's
checksum signature. For integration and lock evidence authenticate the digest
from the trusted run and verify the hashes without the signature command.
Check `subject.txt` against the version, desktop, lock and tested digest.
Use `sources/public-sources.json` for the public base URL, file names and
hashes. Download each URL-encoded file name under that base. Keep the included
project archive, lock, vendor reviews, Skopeo notices, [CycloneDX files](release-sbom.md),
license archives and browser credits with the release. Link these instructions
beside every download. The installer checksum signature also covers `EVIDENCE`.
The additional `sources/retained-rpms.cdx.json` in lock evidence records
every RPM path and hash from the verified snapshot, including build tools.

Missing inputs, source signatures, review records, notices or outputs,
wrong image identity or package inventories, checksum failures, inaccessible
blobs and tag collisions stop the affected publication. Only the protected
publication jobs can sign production evidence. A failed run can leave
evidence without a binary. Preserve it and retry with a fresh version.
The smoke workflow keeps unsigned development media on the test runner and
uploads diagnostics only. Temporary CI artifacts do not provide source access.

## Upstream changes

**Check upstream build inputs** runs every four hours and supports manual dispatch
from `main`. Its report compares the AMD64 Fedora bootc digest, stable Fedora
and Brave RPM inputs, Chunkah and Image Builder with the
[build-input lock](building.md#build-input-lock).
It checks stable Bodhi advisories against the RPM inventory of signed `latest` and
the proposed payload. This includes packages inherited from Fedora bootc. The
report distinguishes fixes present in the proposed payload from advisories that
have yet to reach it. A failed upstream or registry request fails the workflow.
Unresolved security advisories appear at the top of the run summary and trigger
a workflow warning even when the resolved inputs are unchanged. Once the enabled
Fedora mirrors serve the fixed RPMs, dispatch the refresh to resolve them again.

Review the run summary or download `upstream-input-report` for the complete
package and advisory diff. If the inputs resolve differently, the workflow
opens or updates one dependency refresh PR. PRs that include a Fedora security fix receive the `security` label. An
unchanged resolution closes any outstanding refresh PR without changing its
branch or the release channels. Dependabot proposes GitHub Actions updates separately.

Install a private GitHub App on this repository with **Contents**,
**Pull requests** and **Issues** write access. Store its App ID as the Actions
variable `DEPENDENCY_REFRESH_APP_ID` and its private key as the Actions secret
`DEPENDENCY_REFRESH_APP_PRIVATE_KEY`. The workflow uses `GITHUB_TOKEN` to write
the RPM bundle and a short-lived app installation token to update the refresh PR.

GitHub signs refresh commits and appends them to an
`automation/refresh-build-inputs-<main SHA>` branch. The workflow checks the
signature, parent and contents before reconciling the PR. Refreshes resolved
against the same `main` revision reuse its branch and PR. When `main` advances,
the next changed resolution starts a branch from the new revision and closes the
superseded PR. Older branches remain available under the repository's branch
deletion rule.

The refresh verifies that both `ci.yml` and `iso-smoke.yml` start for the exact
PR head, then uses the refresh app to request squash auto-merge. Enable
auto-merge and squash merging in the repository settings. Require the source
and payload checks in the `main` ruleset and keep the refresh app subject to
that ruleset. GitHub waits for the checks and reviews required by `main`. ISO
smoke runs on lock changes and gates the PR merge if its check is required.
The release workflow independently requires the installation suite.
[GitHub workflow-event authentication](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)

## Automated publication

Merging a changed lock generates a candidate for each edition automatically.
To build a single candidate manually, dispatch **Publish signed release** from
`main` and select the edition. You can override the
version with an unused OCI tag. The default version includes the OS version, UTC
date, workflow run number and attempt.

1. The workflow builds a locked payload, rechunks it with the pinned Chunkah
   container, and requires successful CI for the exact source commit. It runs the
   installation, signed upgrade and Greenboot suites on disposable integration
   fixtures.
2. The acceptance job uses a disposable signing key for its fixtures and
   pushes an immutable signed candidate to the integration repository under
   a `candidate-*` tag. A separate VM boots the exact signed `latest`
   digest, temporarily trusts that integration digest, and tests the upgrade
   and rollback. If no `latest` exists, the gate uses signed `testing`.
   Signature failures and registry errors fail the gate. After the gate passes,
   the publisher verifies and copies the exact tested digest before signing it
   for the production repository. The installed repository-matching policy
   continues to work for existing clients.
3. If requested, the workflow builds the distributable production ISO from the
   same digest and lock. The signed `SHA256SUMS` covers the ISO, `EVIDENCE` and `release.json`,
   which records the source commit, lock revision, inventory, baseline and final
   OCI digest.
4. After the gates and any requested ISO build succeed, the workflow advances
   `testing` and then copies that same signed digest to `latest`. It checks the
   ordering, current testing digest and stable baseline before moving the tags.
   A failed upgrade gate can leave a signed tag in the integration repository
   for diagnosis. A failure after production signing can leave an official
   version tag that has passed the upgrade gate. Only the publication job
   receives the production workflow's OIDC credential, after acceptance has
   succeeded. It verifies the candidate again with the public key and exact
   digest passed from acceptance. Both jobs require registry write access.

### Publish an installer

Installed systems receive bootc updates directly from the registry. Routine
releases still build disposable installer media for VM tests. To also produce a
distributable installer, dispatch **Publish signed release** from `main` with
`build_iso` enabled. The installer targets `latest` or `plasma-latest` by edition. The workflow saves the
ISO, metadata, evidence reference and signed checksums as artifacts for 30 days. Save these files
together for long-term distribution.

## Verification

Install Cosign 3.1.4 and Python 3. Verify a payload by its actual digest:

```sh
bash scripts/verify-release.sh ghcr.io/mertensiaos/mertensiaos@sha256:REPLACE_WITH_64_HEX_DIGEST
```

This verifies the Cosign signature against the release workflow identity.
The publisher also checks the digest using the Skopeo verifier shipped in the
OS before moving the channel. Production ISO builds verify the signature and
then import the same immutable digest into local container storage.

For a downloaded ISO, use the verifier from a trusted project checkout. From the
directory containing the installer, metadata, checksums and signature bundle,
pass the checksum file to the script, then verify the ISO bytes:

```sh
bash /path/to/trusted/checkout/scripts/verify-release.sh --checksums SHA256SUMS
sha256sum --check SHA256SUMS
```

## Upgrade and rollback

Installations that trust the previous Cosign public key need a transition
image that contains the new bootc policy and carries both signatures. Before
promoting a keyless-only release to a channel used by these installations,
publish and verify a dual-signed transition digest and let users boot into it.
Keep that digest available for older deployments that return via rollback.
If the previous signing key is unavailable, reinstall from a verified keyless
ISO after backing up user data.

On an installed production system:

```sh
sudo bootc status
sudo bootc upgrade --check
sudo bootc upgrade
sudo systemctl reboot
```

`upgrade` stages the image for the next boot. bootc verifies registry pulls
against `/etc/containers/mertensia-bootc-policy.json`. The installed update
reference follows the selected signed channel. A digest target remains pinned
until it is explicitly switched. The bootc timer stages signed updates daily on
unmetered connections. Users choose when to restart. See
[automatic updates](updates.md) for controls, GNOME Software permission review
and recovery acknowledgement.

Greenboot evaluates local desktop readiness after an update and can initiate
automatic retry reboots and rollback. This does not schedule update downloads.
See [boot health](boot-health.md) for the checks, notifications and recovery limits.

Before a manual rollback, disable automatic staging so it cannot replace the
rollback with another upgrade. Then return to the previous deployment:

```sh
sudo systemctl disable --now bootc-fetch-apply-updates.timer
sudo bootc rollback
sudo systemctl reboot
```

Re-enable the timer when ready with
`sudo systemctl enable --now bootc-fetch-apply-updates.timer`. After automatic
Greenboot recovery, also run `sudo mertensia-update resume` when the problem has
been resolved; this acknowledgement does not itself download or restart.

If a new deployment cannot boot, choose the previous deployment in the firmware
bootloader menu. Rollback does not undo changes to `/var` or encrypted homes;
keep separate user-data backups. See [recovery](recovery.md) if firmware or
Secure Boot changes cause the TPM to request the root recovery key.

The release workflow additionally requires signed persistent/transient failure
fixtures, automatic rollback, GRUB fallback, recovery-event publication and
bounded first-install/unhealthy-fallback retries. See
[automatic recovery tests](testing.md#automatic-greenboot-recovery).

The release workflow requires the integration harness's signed update and
rollback checks before promoting a channel. Ordinary offline CI ISO runs
explicitly skip that coverage; the separate public signed fixture supplies it
for a release.

---

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
