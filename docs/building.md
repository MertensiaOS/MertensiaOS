# Building MertensiaOS

Build on Linux x86_64 using Python 3.11 or newer and rootful Podman. The
container build uses a digest-pinned Fedora® base and a retained RPM bundle. The
ISO builder needs privileged container execution, loop devices and access to
`/var/lib/containers/storage`. Install host tools with
`sudo dnf install podman python3`. Build artifacts belong under `output/` and
are ignored by Git. Reserve ample space for image layers and the ISO. A
practical starting point is 30 GiB free.

The payload `Containerfile` configures GNOME, PAM/systemd-homed, first-boot
setup, initramfs encryption support and the release signature policy. The live
image in `Containerfile.installer` adds the installer and image-builder
contract. `Containerfile.dev` adds a testing account and must never be
published.

The payload selects authselect's `local` profile with `with-systemd-homed` and
`with-group-merging`. Group merging combines `/etc/group` with homed's NSS
memberships so polkit can enumerate encrypted-home administrators in `wheel`.
The image check validates the generated NSS configuration; VM tests check the
administrator and non-administrator through the same group lookup used by
polkit.

Accounts uses a dedicated `mertensia-password` PAM service, with a small native
token collector compiled in the build stage, followed by homed and oo7. The
compiler and PAM headers stay in the build stage. oo7 and its PAM module are
explicit payload dependencies; image checks require the service and all three
modules. See [testing](testing.md) for native PAM and keyring acceptance checks.

Skopeo is rebuilt from the Fedora source RPM with support for matching the
GitHub release workflow's Fulcio certificate identity. The RPM has a
`.mertensia1` release suffix. Skopeo uses the workflow-aware policy for bootc
pulls, while Podman reads the stock-format default-deny policy. Recheck the
patch when updating Skopeo. See
[release trust](releases.md#trust-and-credentials).

## Development

```sh
sudo bash scripts/installer-image.sh  # payload and live container
sudo bash scripts/iso-image.sh        # containers plus generic installer ISO
sudo bash scripts/vm-image.sh         # direct 12 GiB testing disk, not an ISO test
sudo bash scripts/vm-image.sh --composefs  # direct 16 GiB composefs testing disk
```

The direct VM disk has a `testing` user with password `mertensia` and wheel
membership. It exists only for development. A normal installer target requires
at least 24 GiB and receives TPM-backed LUKS root encryption.

The composefs command writes `output/mertensiaos-composefs.raw` and uses GRUB
with the Fedora kernel and separate initramfs on an ext4 root with fs-verity.
This unencrypted development disk exercises bootc's deployment backend. A VM
using Secure Boot can use the existing Fedora shim and GRUB chain. The separate
initramfs and root digest still need a signed UKI for boot-time authentication.

The payload rebuilds the Fedora AccountsService source RPM in a separate build
stage with `system/patches/accountsservice-homed-enumeration.patch`. Upstream
26.27.3 counts system accounts in `/etc/shadow` toward the 50-user homed
enumeration limit, hiding all encrypted-home users on this image. The patch
counts the enumerated users instead. Both daemon and client RPMs retain Fedora
packaging with a `.mertensia2` release suffix. A second hunk rejects
AccountsService's traditional `CreateUser` operation when the image's
`/usr/share/mertensia/homed-accounts-only` marker exists. This prevents callers
from bypassing encrypted-home creation after unlocking GNOME Settings. Review
the enumeration hunk once Fedora ships that fix; retain the creation guard.

GNOME Settings is rebuilt from the Fedora source RPM in a separate stage with
`system/patches/gnome-control-center-mertensia-accounts.patch` and the launcher
code in `system/gnome/`. Its System page opens Mertensia System's Accounts and
OS Updates views; Application Updates opens GNOME Software. GNOME's native Users
subpage is not registered. Settings search, D-Bus activation and
`gnome-control-center system users` (including legacy `users` links) use the
same redirect. The Users desktop entry retains the compatible Accounts launcher.
The RPM retains Fedora packaging with a `.mertensia2` suffix; image policy
checks require that build and its redirected desktop entry. Review the patch
whenever Fedora updates Settings; a failed patch or changed spec stops the
build.

| Variable                    | Default / meaning                                                                                                  |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `MERTENSIA_BUILD_MODE`      | `development`; set `production` for a signed release                                                               |
| `MERTENSIA_PAYLOAD_IMAGE`   | `localhost/mertensiaos:base`; production requires an official GHCR digest                                          |
| `MERTENSIA_INSTALLER_IMAGE` | `localhost/mertensiaos:installer`                                                                                  |
| `MERTENSIA_TARGET_IMAGE`    | Development: payload reference; production: `ghcr.io/mertensiaos/mertensiaos:latest`                               |
| `MERTENSIA_SKIP_BASE_BUILD` | `1` reuses an existing development payload                                                                         |
| `MERTENSIA_BUILD_JOBS`      | `4` independent container build stages in parallel; use `1` on memory-constrained builders                         |
| `MERTENSIA_BUILDER_IMAGE`   | Image Builder from the lock. Development builds may override it                                                    |
| `MERTENSIA_ISO_CACHE_DIR`   | Persistent builder store and RPM metadata; defaults to `.build/image-builder` (use an absolute path for overrides) |
| `MERTENSIA_FORCE_ISO_BUILD` | `1` assembles the ISO even when a verified identical output exists                                                 |

Pass overrides through `sudo env`, because sudo may remove shell environment
variables. The ISO script invokes the installer-container build automatically.

The ISO script prints separate payload, installer, assembly and total times.
Image-builder also reports stage durations and exports its build log and
manifest beside the ISO. Its store and repository metadata survive container
removal. The store can be removed when disk space is needed; the next build
recreates it.

When the payload, installer and builder image IDs, image references and ISO
build recipe are unchanged, the script verifies the existing ISO's full SHA-256
checksum against `mertensiaos-installer.iso-cache.json` and reuses it. Changed
or corrupt inputs trigger a rebuild. Production still verifies the signed
payload before this check. To measure assembly without deleting container
caches, run:

```sh
sudo env MERTENSIA_FORCE_ISO_BUILD=1 bash scripts/iso-image.sh
```

Python application modules are copied after initramfs generation in both images,
so application-only edits reuse the boot assets. The installer uses the same
lock as the payload. Both builds verify the bundle's RPM checksums and upstream
signatures and disable network access for build steps.

Configuration inputs are collected in small `FROM scratch` stages and installed
together using the mappings in `scripts/payload-files.json` and
`scripts/installer-files.json`. Configuration commands run through
`scripts/configure-payload.sh` and `scripts/configure-installer.sh`, which are
mounted only during construction. This avoids committing and scanning the entire
OS for each small file on storage drivers without native overlay diffs. Keep
these stages separate from the application modules to preserve the cache during
UI development.

See [local performance measurements](build-performance.md) for timings and the
storage costs behind this layout.

## KDE Plasma

From the repository root, run this command to build the Plasma edition.

```sh
sudo env MERTENSIA_DESKTOP=plasma bash scripts/iso-image.sh
```

The result is `output/installer/mertensiaos-plasma-installer.iso`. The default
GNOME ISO, its checksum cache and its local image tags stay separate. Both
editions use the same installer and first-boot session. The build selects one of
two sibling images above the common Fedora bootc base. GNOME adds Nautilus,
Ptyxis and Text Editor. Plasma adds Discover, Dolphin, Konsole, Kate, Spectacle,
Gwenview, Okular and Ark. Both installers include their desktop offline.

Until the first input refresh containing Plasma lands, the development build
needs network access to resolve and verify additional Fedora RPMs. The signed
release workflow requires the combined lock. Subsequent refreshes record the
edition transactions and all three inventories in the same retained bundle.

Test the built payload with the normal installer and recovery harness.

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
  MERTENSIA_TARGET_IMAGE=ghcr.io/mertensiaos/mertensiaos:latest \
  bash scripts/iso-image.sh
```

Replace the digest placeholder with the actual release digest. Production mode
verifies the signature against the pinned GitHub workflow identity before
importing the exact digest into the local store under a tag derived from that
digest. Image Builder copies the verified payload under that local tag into the
live system's container store. The installer uses the local image as its offline
source. The build accepts only an official registry digest as input and does not
rebuild the verified payload. Production installs also check target reachability
before erasure and use bootc's enforced signature policy and fetch check.
Networking is therefore required for production installation, even though the
payload is embedded in the ISO.

## Owner-enrolled UKI prototype

The prototype combines the Fedora kernel, MertensiaOS initramfs and a supplied
command line into one signed EFI image. It also puts a signed PCR 11 policy for
the early initrd phase into that image. Use separate Secure Boot and TPM policy
keys. Supply the private keys from outside the checkout and retain them in the
signing environment. The output contains the verified EFI image and two public
files for enrollment.

```sh
python3 scripts/build-uki-prototype.py \
  --kernel /path/to/vmlinuz --initramfs /path/to/initramfs.img \
  --cmdline /path/to/cmdline --os-release /path/to/os-release \
  --secure-boot-certificate /path/to/secure-boot.pem \
  --secure-boot-key /path/to/secure-boot.key \
  --pcr-key /path/to/pcr-policy.key --output /path/to/new-output-directory
```

For a sealed bootc image, use `--sealed-root` and `--kernel-directory` instead
of the four standalone boot inputs. The rootfs supplies its OS metadata and boot
arguments. The kernel directory supplies the split `vmlinuz` and
`initramfs.img`. bootc adds the rootfs digest to the UKI command line. The
builder checks the embedded command line after verifying the Secure Boot
signature. It rejects duplicate composefs digests and any composefs digest that
permits missing fs-verity. When investigating a digest mismatch, the pinned
bootc can also compute the digest from the image in container storage with
`bootc container compute-composefs-digest-from-storage`. For a standalone
command line built from that digest, pass `--require-fs-verity` to run the same
check on the signed UKI.

For the sealed MertensiaOS payload test, compute that digest from the assembled
container image after splitting out the kernel and initramfs and installing the
signed systemd-boot binary. Embed it as `composefs.digest=v1-sha512-12:<digest>`
with `root=gpt-auto`. Then add the signed UKI at
`/boot/EFI/Linux/<kernel-version>.efi` and install the resulting image onto a
disposable disk to check the digest again. Keep the rest of the image unchanged
after computing the digest. In the full-payload test, bootc accepted the digest
from container storage and rejected the digest computed directly from the
unpacked build directory. Use a systemd-boot binary that supports the BLS `uki`
field. bootc writes that field in the installed entry for the sealed deployment.

For an opt-in installer test, label the sealed payload
`io.github.mertensiaos.boot-layout=sealed-composefs` and put the base64-encoded
DER owner certificate in `io.github.mertensiaos.mok-certificate`. Build the ISO
with `MERTENSIA_BOOT_LAYOUT=sealed-composefs` and set
`MERTENSIA_INSTALLER_BASE_IMAGE` to the matching unsplit image with the kernel
and initramfs needed for live boot. The installer writes Fedora shim,
MokManager, and the public certificate to the installed EFI partition. Its
completion screen shows the certificate fingerprint for owner verification. Use
the recovery key for first boot after enrollment and run
`sudo mertensia-reseal-root` from the running system to enroll TPM unlock. The
disposable full-payload test used an older loader, so its ESP entry invoked the
same signed image through the BLS `efi` field. The unencrypted test disk booted
through Fedora shim with its test certificate enrolled and mounted the sealed
composefs root with Secure Boot enabled. The same payload also passed a
disposable encrypted installation through `bootc install to-filesystem`. The
test used a discoverable GPT root partition, ext4 with fs-verity, and empty root
and boot mount specifications so the installed path uses the UKI's signed
command line. After installing the test shim on the ESP, the disk booted with
its recovery key. `--bootloader` optionally signs a systemd-boot EFI binary with
the same owner certificate. Keep both private keys and the output outside the
sealed rootfs. Supply the pinned Fedora shim and matching MokManager as `--shim`
and `--mok-manager` to assemble an x86-64 test ESP under `esp/` in the output.
It contains the firmware fallback path, the signed loader and UKI, and the
public certificate that the owner can select in MokManager.

The build host needs `ukify`, the systemd EFI stub, `systemd-measure` with TPM
userspace libraries, `sbsign`, `sbverify` and OpenSSL. For experiments use
disposable keys and a VM. The intended owner flow enrolls `mertensia-mok.der`
through Fedora shim's MokManager and authorizes TPM unlock with
`mertensia-pcr11.pem` after the approved boot path is available.

For a VM trust test, place the DER certificate on the test EFI volume. Use
MokManager's **Enroll key from disk** action, inspect and confirm the
certificate, then reboot the same VM with its EFI variables preserved. A fresh
factory-trust VM should reject the prototype UKI. An enrolled VM should start
its kernel with Secure Boot still enabled.

The VM unlock test binds a disposable LUKS2 volume to Secure Boot PCR 7 and the
signing key for PCR 11. A second UKI with a different measured command line and
the same TPM signing key can unlock the existing volume without changing its
enrollment. A UKI signed for Secure Boot but carrying a policy from a different
TPM signing key cannot unlock that volume. The installer policy also needs to
account for companion files on the EFI partition. systemd-stub measures these
separately in PCRs 12 and 13.

The installed release path still uses OSTree and per-disk LUKS kernel arguments.
The pinned bootc version selects composefs for UKIs and rejects external kernel
arguments for that boot path. The signed command line must work across disks.
Use the discoverable x86-64 root partition type for an encrypted root on the
same disk as the EFI partition. systemd uses the boot loader's EFI partition
identifier to locate that disk. In the disposable GPT test, a UKI with
`root=gpt-auto` found that partition, opened its LUKS mapping through the TPM,
and mounted the prepared ext4 filesystem at `/sysroot` during early boot. The
test filesystem contained no installed operating system. Production still needs
release signing and acceptance coverage for installation, upgrade, rollback, and
recovery through the release ISO.

## Build-input lock

[`build-inputs/lock.json`](../build-inputs/lock.json) pins the Fedora bootc
x86_64 manifest shared by all payload stages, Chunkah, Image Builder, and the
RPM inputs. A retained lock also pins a GHCR bundle. It records each Fedora and
Brave binary RPM and transitive dependency, each installer RPM, and the source
RPMs and build dependencies for AccountsService, GNOME Settings and Skopeo.
Transactions include the expected installed changes. The payload inventory
includes packages inherited from Fedora bootc.

If Quay cannot serve the base, the build tries the same manifest digest at
`registry.fedoraproject.org/fedora-bootc`. The package bundle is also pulled by
digest. The build checks every RPM's SHA-256 and identity. It verifies each
signature with the Fedora release key from the pinned base or the checked-in
Brave key. The build fails on missing artifacts, invalid signatures, changes to
the RPM recipe, or a mismatched transaction or payload inventory. Production
installers verify that the signed payload declares the same lock revision.

To resolve new inputs explicitly and publish a proposal, run **Check upstream
build inputs** on `main` in GitHub Actions. Maintainers can also refresh changes
to the RPM recipe on a feature branch. Use an empty, new snapshot directory and
authenticate Podman to the project's public integration package with package
write access.

```sh
sudo python3 scripts/build-inputs.py refresh .build/refresh .build/proposed-inputs.json
sudo python3 scripts/build-inputs.py retain .build/refresh .build/proposed-inputs.json
git diff -- build-inputs/
```

For local review without publishing, refresh into `.build/local-rpms` and use
`python3 scripts/build-inputs.py stage .build/local-rpms .build/proposed-inputs.json`
instead of `retain`. The staged lock says `"bundle": "local"`. Development
builds read this snapshot or an explicit `--snapshot` and verify the same hashes
and signatures. The RPM files are ignored by Git. Another checkout needs the
matching snapshot or a new refresh. For local-only locks, payload CI and ISO
smoke jobs resolve and stage a fresh development snapshot on each runner. These
jobs test the recipe against current packages and can differ from the original
snapshot. Retained locks always use the pinned bundle. Production builds require
`retain` with the matching draft and snapshot. Never replace the local marker
with an older bundle digest.

The identity base image is flattened after removing the inherited OSTree object
store. This prevents the original release files from surviving beneath the
MertensiaOS files. Release rechunking still splits the resulting filesystem for
updates. The installer and release checks inspect each Podman overlay layer. Run
`sudo python3 scripts/audit-distribution.py IMAGE` for a separate check.

The retained `lock-*` tags in `mertensiaos-integration` keep the exact upstream
RPM bytes available to older commits. Configure retention for disposable `run-*`
tags separately. Review older bundles for superseded branding and codecs before
reuse. For local replay, pass `--snapshot /path/to/retained-rpms` to the build
wrapper. The same checks apply.

## Comparing independent builds

Locked container builds use a fixed timestamp of 2000-01-01 UTC for OCI
metadata. Podman versions that support rewriting layer timestamps also apply it
to new layers. The same `SOURCE_DATE_EPOCH` is available to RPM, DNF and dracut
inside the build. The RPM build hostname is fixed, and the build checkpoints
DNF's transaction history and drops generated caches before committing the
layers. The Skopeo build trims compiler paths. The ISO build fixes Image
Builder's manifest seed, sets the same source epoch on the osbuild pipelines and
embeds unpacked container layers. SquashFS stores identical files shared by the
live desktop and the install image only once. The bootloader reads the live
initramfs from `/images/pxeboot/initrd.img`. After copying it there, the build
excludes that file from the live root while retaining the installed system's
initramfs in the offline store. Before SELinux labeling, the build makes overlay
link names deterministic, normalizes layer creation times and clears temporary
lock tokens in the offline store. Image manifests, layer contents and tar-split
metadata stay unchanged. The build also normalizes the EFI filesystem and
`.discinfo` timestamps.

Use the same checkout, Podman version and build arguments for both runs. The
following check rebuilds every payload layer twice and compares the local OCI
manifests. Run the builds sequentially. Check available space for both Podman's
image store and the workspace, since both builds leave layers in the store. Put
temporary RPM copies under `.build/` to avoid filling a memory-backed `/tmp`. To
compare release payloads, use the same `--label` arguments in both builds and
run `scripts/rechunk-image.sh` on each before inspecting its manifest. Release
order and the upgrade baseline are image labels.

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

## Fresh-checkout validation

```sh
python3 scripts/check-source.py
python3 tests/run_tests.py
sudo python3 scripts/build-inputs.py build payload localhost/mertensiaos:base
sudo bash scripts/validate-image.sh localhost/mertensiaos:base
```

All `COPY` inputs must be tracked in Git. Commit source, configuration, branding
and tests together; do not commit `output/`, local container stores, private
signing keys or credentials.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
