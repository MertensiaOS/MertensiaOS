# Signing sealed boot candidates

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
   desktop health and EFI refresh succeed.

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

## Run and validate

After each successful GNOME or Plasma publication, the release workflow calls
the signer with that edition's published digest. A signing failure leaves the
existing publication in place. To retry manually, run **Sign sealed boot
candidate** on `main` with an immutable `sha256:…` digest from a published,
public MertensiaOS release. A separate job checks the production Cosign identity
and boots a disposable, instrumented build through the sealed installer and TPM
recovery tests. It has no access to the signing environment. After it passes,
the signer imports the same published digest again on a fresh runner and
verifies Cosign. It decodes keys under a private directory on the runner's
shared-memory filesystem and removes them on exit. Before upload, it imports the
exported archive, compares the image configuration digest (including layer diff
IDs), checks both public identities and the loader signature, and verifies that
changing each UKI boot input invalidates its signature. The seven-day artifact
contains the source reference, an OCI archive and unsigned transfer checksums.
Retrieve it from the trusted run. Verify with `sha256sum -c SHA256SUMS`, then
import on a disposable host with `sudo -n podman load -i sealed.oci`. Compare
the public MOK fingerprint with the offline record before enrollment.

Sealing changes the digest. The candidate needs its own install, upgrade,
rollback and Secure Boot tests before publication. The job has no registry write
permission and leaves release channels unchanged. Use disposable keys for
[development builds](building.md#owner-enrolled-uki-prototype).

## Rotation and incidents

Test a new MOK on recovery media and enroll it alongside the old certificate
before deploying a new loader or UKI. For a PCR key change, prepare for
passphrase unlock, reseal against the new public key, then test a cold boot.
Keep a working recovery path before deleting old enrollments. Replacing a GitHub
secret does not revoke trust on installed machines. If exposure is suspected,
stop signing, remove the secrets, audit runs and artifacts, and use trusted
recovery media to remove compromised MOKs and replace affected TPM enrollments.
Rebuild from known-good inputs before resuming releases.
