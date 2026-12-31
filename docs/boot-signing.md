# Signing and releasing verified boot images

Cosign authenticates the published OCI image. Firmware and shim need a
persistent Secure Boot identity for systemd-boot and the UKI. TPM unlock uses a
separate key for signed PCR 11 policies. GitHub Actions can use both keys on an
ephemeral runner. A compromised runner or trusted workflow can copy them. Base64
is only an encoding.

## What the chain verifies

1. The installer verifies the release identity and installs shim. The owner
   enrolls the MertensiaOS certificate through MokManager. Firmware must trust
   the shipped shim and have Secure Boot enabled.
1. Shim authenticates systemd-boot. The signed unified kernel image (UKI)
   carries the kernel, initramfs, command line, composefs digest, PCR public key
   and signed PCR policies. The initramfs requires fs-verity for the composefs
   deployment identified by that digest.
1. After the first recovery-key boot, the owner enrolls the TPM. Unlock binds
   PCRs 7, 12 and 13 and requires a signed PCR 11 policy. Keep the recovery key
   offline for firmware, trust database or TPM changes.
1. Automatic updates require the registry signature policy, increasing release
   order for a new digest, the existing MOK certificate and PCR public key, and
   strict composefs verification. The machine confirms a trial only after local
   desktop health succeeds and the matching boot entry is uncounted.

The EFI partition and boot counters remain writable. A party with disk access
can disrupt startup or select an older trusted image. Release ordering is a
local updater check and provides no hardware rollback protection. The verified
root excludes mutable configuration, user data and runtime state. A compromised
administrator or signing runner can undermine these controls. A successful
health check establishes desktop readiness and says nothing about whether an
authorized build is benign.

## Configure GitHub before uploading keys

1. Protect changes to `main`, especially workflows, scripts, release trust
   policy and build inputs. Create the
   [GitHub environment](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
   `boot-signing` with selected branches restricted to `main` and no tags. For
   unattended signing, leave required reviewers disabled. Enforce review of
   sensitive changes before merge. Adding an environment reviewer pauses each
   signing job until approval.
1. Any workflow running on the allowed branch can request the environment's
   secrets. The signer runs bootc from the verified image with privileged access
   to container storage. Review the workflow, scripts and release inputs as
   trusted code.

## Generate the two signing keys

From the checkout on a trusted Linux workstation, choose a new directory on
encrypted storage outside the repository. The helper creates two unencrypted
RSA-3072 private keys and a ten-year public code-signing certificate. It refuses
to overwrite an existing directory. The example assumes an encrypted home
directory.

```bash
bash scripts/generate-boot-keys.sh "$HOME/mertensia-boot-keys"
```

Save the printed certificate fingerprint separately for enrollment checks. Make
an encrypted offline backup of all three files before uploading. Reuse these
keys across releases. Keep disk recovery passphrases available.

## Provision the environment

Use an authenticated GitHub CLI on that machine. Confirm the repository and
environment protections first. These commands use GNU base64 and pass private
keys over standard input. Never store them as repository secrets, variables,
artifacts or workflow inputs.

```bash
set -euo pipefail
cd "$HOME/mertensia-boot-keys"
target=(--repo github.com/MertensiaOS/MertensiaOS --env boot-signing)
base64 -w0 mok.key | gh secret set MERTENSIA_SECURE_BOOT_KEY_B64 "${target[@]}"
base64 -w0 pcr.key | gh secret set MERTENSIA_PCR_KEY_B64 "${target[@]}"
gh variable set MERTENSIA_SECURE_BOOT_CERT_B64 "${target[@]}" --body "$(base64 -w0 mok.pem)"
pin=$(openssl pkey -in pcr.key -pubout | sha256sum | cut -d' ' -f1)
gh variable set MERTENSIA_PCR_PUBLIC_SHA256 "${target[@]}" --body "$pin"
```

## First release and subsequent updates

1. Restrict both the `release` and `boot-signing` environments to protected
   `main`. Grant the release workflow package write access. Both GHCR packages
   must support anonymous pulls. Use fresh, isolated x86-64 runners with KVM and
   enough disk for the image store, ISO assembly and encrypted guest. Never
   share a runner or container store between pull requests and signing.
1. Check `python3 scripts/build-inputs.py check-retention`. If the lock is
   local, run **Check upstream build inputs** and merge its reviewed retained
   lock PR first. An edition with no previous sealed release starts with a fresh
   install. No transition image is required.
1. Run **Publish signed release** on `main` for each desired desktop with
   `build_iso` enabled. Use a fresh version on retries. Subsequent lock changes
   build both editions and update installed systems without requiring a new ISO.
1. Verify the [signed ISO checksums](releases.md#verification) on a trusted
   computer before writing media. Compare the certificate fingerprint with the
   offline record. In MokManager choose **Enroll key from disk**, select
   `mertensia-mok.der` from the installed EFI partition and confirm the
   identity. Boot with the disk recovery passphrase, enable TPM unlock during
   [first-boot setup](installation.md#enable-automatic-unlock), then cold boot
   and confirm TPM unlock. Keep the recovery passphrase offline.

The base image is signed first. A disposable-key VM tests installation and TPM
recovery before the protected signing job imports the exact verified digest. The
signer decodes keys in private shared memory, removes them on exit and checks
the exported OCI archive, loader, PCR key and signed UKI sections. The manual
**Sign sealed boot candidate** workflow only produces a seven-day diagnostic
artifact. Use the full release workflow to publish.

A separate runner checks the archive against the signing job's SHA-256 output,
copies the manifest without changing its digest and signs it with a disposable
integration key. On the first release it installs that payload under Secure
Boot. Later runs install the previous sealed release, check that the wrong
signer is rejected, stage the exact candidate with the automatic update service,
boot it and roll back. The temporary agent and fixture trust live only in the
VM’s writable configuration. Only the protected release job can then copy the
verified manifest to production and sign its new digest with Cosign. Requested
ISOs embed that digest. The updater follows `latest` for GNOME or
`plasma-latest` for Plasma. Promotion checks the tested baseline, desktop,
release order and both trust identities before moving the tag. A failed run may
leave an immutable version without advancing the channel.

## Loader maintenance

Normal updates change UKIs and roots while preserving the known-working shim,
MokManager and systemd-boot on disk. Monitor loader advisories and revocations
separately. Before a firmware revocation or loader transition, test new signed
media on the hardware, back up data, keep independent bootable recovery media
and reinstall with the updated chain. An OS rollback cannot repair a revoked
loader. There is no unattended loader rotation.

## Rotation and incidents

Test a new MOK on recovery media and enroll it alongside the old certificate
before deploying a new loader or UKI. For a PCR key change, prepare for
passphrase unlock, reseal against the new public key, then test a cold boot.
Keep a working recovery path before deleting old enrollments. Replacing a GitHub
secret does not revoke trust on installed machines. If exposure is suspected,
stop signing, remove the secrets, audit runs and artifacts, and use trusted
recovery media to remove compromised MOKs and replace affected TPM enrollments.
Rebuild from known-good inputs before resuming releases.
