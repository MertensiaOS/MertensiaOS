# Building MertensiaOS

Build on Linux x86_64 using Python 3.11 or newer and rootful Podman. The
container build uses a digest-pinned Fedora® base and a retained RPM bundle. The
ISO builder needs privileged container execution, loop devices and access to
`/var/lib/containers/storage`. Install host tools with
`sudo dnf install podman python3`. Build artifacts belong under `output/` and
are ignored by Git. Reserve ample space for image layers and the ISO. A
practical starting point is 30 GiB free.

See [architecture](architecture.md) for the image layout and
[release trust](releases.md#trust-and-credentials) for signature policy.

## Development

```sh
sudo bash scripts/installer-image.sh  # payload and live container
sudo bash scripts/iso-image.sh        # containers plus generic installer ISO
sudo bash scripts/vm-image.sh         # direct 12 GiB testing disk, not an ISO test
sudo bash scripts/vm-image.sh --composefs  # direct 16 GiB composefs testing disk
```

Direct VM images bypass installation and include a wheel user named `testing`
with password `mertensia`. Never distribute them. The `--composefs` variant is
unencrypted and uses a separate initramfs.

### Build options

| Variable                    | Default / meaning                                                                                                  |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `MERTENSIA_BUILD_MODE`      | `development`; set `production` for a signed release                                                               |
| `MERTENSIA_PAYLOAD_IMAGE`   | `localhost/mertensiaos:base`; production requires an official GHCR digest                                          |
| `MERTENSIA_INSTALLER_IMAGE` | `localhost/mertensiaos:installer`                                                                                  |
| `MERTENSIA_TARGET_IMAGE`    | Development: payload reference; production: the desktop’s sealed channel                                           |
| `MERTENSIA_SKIP_BASE_BUILD` | `1` reuses an existing development payload                                                                         |
| `MERTENSIA_BUILD_JOBS`      | `4` independent container build stages in parallel; use `1` on memory-constrained builders                         |
| `MERTENSIA_BUILDER_IMAGE`   | Image Builder from the lock. Development builds may override it                                                    |
| `MERTENSIA_ISO_CACHE_DIR`   | Persistent builder store and RPM metadata; defaults to `.build/image-builder` (use an absolute path for overrides) |
| `MERTENSIA_FORCE_ISO_BUILD` | `1` assembles the ISO even when a verified identical output exists                                                 |

Pass overrides through `sudo env`. The ISO script builds the installer
automatically and writes the manifest and stage log beside the ISO. Cache hits
require matching inputs and a verified checksum. Production builds also verify
the payload signature.

### Maintaining the image

- Keep configuration in the payload and installer file manifests. Copy Python
  modules after initramfs generation so UI edits can reuse the boot assets.
- Review `system/patches/` when refreshing RPMs. AccountsService must list
  encrypted users and reject traditional account creation. GNOME Settings must
  redirect Users to Accounts. Skopeo must verify the release workflow identity.
- Keep authselect's `with-systemd-homed` and `with-group-merging` enabled so
  Polkit can find encrypted-home administrators in `wheel`. See
  [testing](testing.md) for the PAM, keyring and VM checks.

## KDE Plasma

From the repository root, run this command to build the Plasma edition.

```sh
sudo env MERTENSIA_DESKTOP=plasma bash scripts/iso-image.sh
```

The Plasma ISO is `output/installer/mertensiaos-plasma-installer.iso`. Both
editions use the same input lock, installer and setup session. Their local image
tags, ISO files and caches are separate.

Run the installer tests against the Plasma payload.

```sh
sudo bash scripts/test-iso.sh --build --base-image localhost/mertensiaos:plasma-base
```

## Production

Publish and sign the payload first, as described in [releases](releases.md). Use
its immutable digest to select the embedded payload and a signed channel tag as
the installed update target:

```sh
sudo env MERTENSIA_BUILD_MODE=production \
  MERTENSIA_PAYLOAD_IMAGE=ghcr.io/mertensiaos/mertensiaos@sha256:REPLACE_WITH_64_HEX_DIGEST \
  MERTENSIA_INSTALLER_BASE_IMAGE=ghcr.io/mertensiaos/mertensiaos@sha256:REPLACE_WITH_UNSPLIT_SOURCE_DIGEST \
  MERTENSIA_TARGET_IMAGE=ghcr.io/mertensiaos/mertensiaos:latest \
  bash scripts/iso-image.sh
```

Production builds import the verified official digest and embed it in the ISO.
The installer checks access to the signed update target before erasing the disk,
so production installation still requires networking.

## Build-input lock

The [lock](../build-inputs/lock.json) pins the base, build tools, RPMs and
expected inventories. Builds verify package identity, hashes, signatures and
transactions. Production requires a retained bundle and a signed payload with
the matching lock revision.

Use **Check upstream build inputs** on `main` for a refresh PR. To publish a
bundle manually, authenticate rootful Podman with package write access and start
with a new snapshot directory.

```sh
sudo python3 scripts/build-inputs.py refresh .build/refresh .build/proposed-inputs.json
sudo python3 scripts/build-inputs.py retain .build/refresh .build/proposed-inputs.json
git diff -- build-inputs/
```

For local review, refresh into `.build/local-rpms` and replace `retain` with
`stage`. A local lock needs its matching snapshot or an explicit `--snapshot`
path. CI resolves local locks afresh, so package versions can differ. Never
substitute an older bundle digest. Preserve `lock-*` tags when cleaning up
disposable `run-*` images.

## Comparing independent builds

Use the same checkout, Podman version and arguments. Allow space for two
uncached builds. For release comparisons, pass identical labels and rechunk both
images before comparing manifests.

```sh
set -eu
mkdir -p .build
comparison="$(mktemp -d "$PWD/.build/repro.XXXXXX")"
for run in a b; do
  image="localhost/mertensiaos:repro-$run"
  sudo env TMPDIR="$comparison" python3 scripts/build-inputs.py build payload "$image" --no-cache --jobs 1
  sudo skopeo inspect --raw "containers-storage:$image" > "$comparison/$run.json"
done
sha256sum "$comparison/a.json" "$comparison/b.json"
cmp "$comparison/a.json" "$comparison/b.json"
```

For the installer image, use `build installer` in the same loop and add
`--parent` with a single fixed payload reference for both runs. To test ISO
assembly independently, keep the same payload and installer image contents, set
`MERTENSIA_FORCE_ISO_BUILD=1` for both runs, and use a different empty
`MERTENSIA_ISO_CACHE_DIR` for each. Record the ISO SHA-256 after each run, since
the output path is reused.

## Validate the image

Run the [source and unit checks](../README.md#run-checks), then validate the
built payload with
`sudo bash scripts/validate-image.sh localhost/mertensiaos:base`.

## Owner-enrolled UKI prototype

This experimental path uses a signed unified kernel image (UKI) and sealed
composefs. Production uses OSTree. Work in a disposable VM with separate Secure
Boot and PCR policy keys. Keep private keys and output outside the checkout and
sealed root. Install `ukify`, the systemd EFI stub, `systemd-measure`, TPM
userspace libraries, `sbsign`, `sbverify` and OpenSSL.

### Build a sealed development payload

Use a trusted local payload built with one kernel and an empty `/boot`, plus an
unsigned systemd-boot binary supporting the BLS `uki` field. The helper uses
rootful Podman and Buildah. It runs the payload's bootc with access to the host
container store and mount privileges. Use a dedicated build VM. Allow space for
an unpacked copy of the image on a filesystem supporting anonymous temporary
files under `/var/tmp`. Choose a new output tag.

```sh
sudo -n bash scripts/seal-payload.sh \
  localhost/mertensiaos:base localhost/mertensiaos:sealed \
  /usr/lib/systemd/boot/efi/linuxx64.efi.stub \
  /usr/lib/systemd/boot/efi/systemd-bootx64.efi \
  /path/to/secure-boot.pem /path/to/secure-boot.key /path/to/pcr-policy.key

sudo -n env MERTENSIA_BOOT_LAYOUT=sealed-composefs \
  MERTENSIA_PAYLOAD_IMAGE=localhost/mertensiaos:sealed \
  MERTENSIA_INSTALLER_BASE_IMAGE=localhost/mertensiaos:base \
  bash scripts/iso-image.sh
```

The helper splits the kernel, signs the loader and commits the root before
computing its composefs digest. It signs the UKI with that digest and adds the
owner certificate and boot layout labels. It checks the packaged UKI, loader
signature and final storage digest before assigning the requested tag. Keep the
printed SHA-256 certificate fingerprint for enrollment. This process does not
publish an image or sign the OCI manifest.

The sealed build masks `bootloader-update.service`. Fedora's bootupd does not
manage the owner-signed systemd-boot installed behind shim. OS updates preserve
the shared EFI executables. See
[sealed boot recovery](recovery.md#sealed-boot-trials).

To test a copy of the signed UKI from `/boot/EFI/Linux/`, install Python
`pefile` and run the following check. It verifies the original signature,
changes each boot input in a temporary copy and requires signature rejection.

```sh
python3 tests/integration/check_signed_uki.py /path/to/kernel.efi /path/to/secure-boot.pem
```

### Build a standalone UKI

```sh
python3 scripts/build-uki-prototype.py \
  --kernel /path/to/vmlinuz --initramfs /path/to/initramfs.img \
  --cmdline /path/to/cmdline --os-release /path/to/os-release \
  --secure-boot-certificate /path/to/secure-boot.pem \
  --secure-boot-key /path/to/secure-boot.key \
  --pcr-key /path/to/pcr-policy.key --output /path/to/new-output-directory
```

For a sealed image, replace the standalone boot inputs with `--sealed-root` and
`--kernel-directory`. Use a signed systemd-boot supporting the BLS `uki` field.
Compute the digest from the assembled image with
`bootc container compute-composefs-digest-from-storage`. Keep the filesystem
unchanged after hashing. For a standalone command line, use
`composefs.digest=v1-sha512-12:<digest>`, `root=gpt-auto` and the builder's
`--require-fs-verity` check. The signed command line must work across disks. Use
the discoverable x86-64 root partition type on the EFI disk.

For a test EFI partition, pass `--bootloader`, `--shim` and `--mok-manager`.
Verify that a fresh VM rejects the UKI before enrollment. In MokManager, verify
the fingerprint before enrolling `mertensia-mok.der`. Preserve EFI variables
across reboots and check Secure Boot remains enabled.

For a manually assembled installer payload, set
`io.github.mertensiaos.boot-layout=sealed-composefs` and put the base64-encoded
DER owner certificate in `io.github.mertensiaos.mok-certificate`. The ISO
builder detects the sealed layout from the payload label. An explicit
`MERTENSIA_BOOT_LAYOUT=sealed-composefs` also checks that label. Set
`MERTENSIA_INSTALLER_BASE_IMAGE` to the matching unsplit image with the kernel
and initramfs needed for live boot. The installer writes Fedora shim,
MokManager, and the public certificate to the installed EFI partition. Its
completion screen shows the certificate fingerprint for owner verification. Use
the recovery key for first boot after enrollment. On the last setup screen,
leave **Unlock automatically with the TPM** on and enter the key again.

Test TPM policy with disposable LUKS volumes. PCR 7 covers Secure Boot, the
signed PCR 11 policy covers the UKI, and PCRs 12 and 13 cover EFI companion
files. Check both accepted and untrusted signing keys.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
