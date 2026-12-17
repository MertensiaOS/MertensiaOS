# Corresponding sources for MertensiaOS releases

Treat source availability as a prerequisite for **every** binary publication,
including test images, retained RPM bundles and installers. An inventory,
a Git tag, an upstream URL or a successful build alone cannot supply the
source. Keep the actual files. Use a trusted build checkout and images.
The commands below assemble local artifacts and do not upload anything.

## Capture the build

Use Python 3.11 or newer, Git and Podman, in the checkout and Podman store
used by the build. For rootful builds run the capture command with
`sudo -n` as in [building](building.md). Use the exact immutable release
version, payload and live installer built together. Run separately for each
desktop, with fresh output paths. For example, with `VERSION` set by the
release job and the local tags adjusted to match that job:

```sh
python3 scripts/release-sources.py --desktop gnome --version "$VERSION" \
  --image localhost/mertensiaos:release \
  --installer-image localhost/mertensiaos:installer \
  --output "output/evidence/gnome-$VERSION"
```

For Plasma use `--desktop plasma`, its version (including the release
workflow's `plasma-` prefix), its payload and its live image, normally
`localhost/mertensiaos:plasma-installer`. Omit `--installer-image` only
for evidence limited to a payload. Capture the actual installer before
shipping an ISO. Preserve its ISO checksum and final registry manifest
digest in the signed release record alongside the evidence digest. Local
image IDs and digests describe what was inspected. A registry push or ISO
assembly can change representation.

The tool resolves each image once and queries RPM in a read-only,
network-disabled container. It checks name, epoch, version, release, arch
and SOURCERPM against the lock, excluding RPM key records. It applies the
installer transaction to that desktop, accounting for already installed
dependencies. It records licenses and vendors, rejects unmapped origins,
and groups binaries by the exact source header. For example, the source
of kernel-core comes from its header, including the exact kernel release.
The lock supplies the original SRPM filename and SHA-256 for each rebuild.
The locally generated Plasma defaults must match plasma-workspace.

Release capture requires a retained lock, matching recipe, clean checkout,
desktop, input-lock and source revision labels. For a staged RPM refresh,
use `--version "lock-$(python3 scripts/build-inputs.py revision)"` with
the refresh images. Only this matching local lock may differ from HEAD.
This mode requires the refresh label and adds sources for all binaries
in the bundle, including tools and build dependencies. Preserve its final
retained digest in the publication record. Run both editions.

For development add `--check-only` to validate installed RPMs with a
local lock and unpublished edits. This skips recipe and revision checks,
does not archive the checkout and cannot be submitted to the assembler.
None of these modes downloads SRPMs.

Capture writes `sources.json` and `sources.sha256`. Release and refresh
capture also write `project.tar.gz` from the exact Git commit and a
separate `lock.json` for the actual inputs. The manifest binds the two
files by SHA-256. Authenticate its digest via the trusted build or signed
evidence before assembly. A checksum received with untrusted files cannot
authenticate them. The status `requires-source-assembly` is intentional.

## Collect and verify the files

Use a dedicated, adequately provisioned worker with Python 3.11+, Fedora
RPM tools (`rpm`, `rpmkeys`, `rpm2cpio`), GNU cpio and trusted Fedora
release public keys. Keep a private, single-writer cache and space for
both the cache and a full output copy. Use a fresh, non-public staging
directory on the destination filesystem. A full set can be very large.

Seed the flat cache with the exact signed SRPMs retained during refresh.
For example, for a verified local RPM snapshot:

```sh
mkdir -p "$CACHE"
cp "$SNAPSHOT"/*-source/*.src.rpm "$CACHE/"
```

Prefer collecting at input refresh time, before mirrors rotate. For a
retained bundle use its immutable reference in the lock and copy the
three files from `/rpms/*-source/` in the bundle. Get all other exact
SRPMs from the signed distribution repositories or a previously verified
archive. On a Fedora 45 worker, for example, with `EVIDENCE` pointing
to one capture, `MANIFEST_SHA256` from the trusted build and `DEST` a
new directory:

```sh
python3 scripts/assemble-sources.py --evidence "$EVIDENCE" \
  --sha256 "$MANIFEST_SHA256" --cache "$CACHE" --output "$DEST" \
  --fedora-key /usr/share/pki/rpm-gpg/RPM-GPG-KEY-fedora-45-x86_64 \
  --mirror 'https://dl.fedoraproject.org/pub/fedora/linux/updates/45/Everything/source/tree/Packages/{initial}/{file}' \
  --mirror 'https://dl.fedoraproject.org/pub/fedora/linux/releases/45/Everything/source/tree/Packages/{initial}/{file}'
(cd "$DEST" && sha256sum --check SHA256SUMS)
```

Omit both `--mirror` arguments for a completely offline check. Repeat
`--mirror` for a project archive or another HTTPS mirror. Templates
accept `{file}`, `{initial}` (lowercase), `{name}`, `{version}` and
`{release}` from the required SRPM. Repeat `--fedora-key` only for
independently authenticated Fedora keys appropriate to this build.
Use the release number in the lock when adapting the example. The tool
uses an isolated RPM database, requires signatures and checks the source
package flag and exact name-version-release. A signed repack with a
different digest fails for a pinned rebuild. Ordinary SRPMs are matched
by signed source identity and hashed at assembly. Binary RPM hashes are
never used as SRPM hashes.

Collection reports missing and rejected files together. A cached failure
requires investigation and replacement with the authenticated original.
Verified downloads survive a retry. If the exact signed source is missing,
recover it from retention or rebuild with a new reviewed lock. Never
substitute a nearby release, accept an unsigned download, or infer a
version from a subpackage. Invalid evidence, conflicting package metadata,
a changed notice layout, failed verification or an existing destination
stop assembly. Only a successful run creates the final directory.

### Vendor exceptions

Brave Origin and brave-keyring require **separate** reviews. Their RPM
source names are lookup keys. They do not establish the existence of a
Fedora SRPM, exact source correspondence or permission to redistribute.
See [Brave](brave.md) and [MPL 2.0 sections 3.1–3.4](https://www.mozilla.org/en-US/MPL/2.0/).
Obtain matching source, build and packaging inputs, bundled dependencies,
license texts, notices and the launcher changes. Verify the binary hashes
against the vendor inputs and review branded distribution, modifications
and component terms with the responsible rights reviewer. Unresolved
rights or incomplete source block publication. Remove the component and
rebuild if they cannot be resolved.

For **each** vendor record, use its complete source key from `sources.json`,
including `.src.rpm`. Place a reviewed source archive at
`$CACHE/<key>.tar.gz` and a public JSON record at `$CACHE/<key>.json`.
The following template deliberately fails pending review:

```json
{
  "source_rpm": "<key>",
  "binary_sha256": "<locked binary SHA-256>",
  "archive_sha256": "<source archive SHA-256>",
  "approved": false,
  "public_notice": "<versions, source provenance, changes, terms, notices and access instructions>"
}
```

Only the authorized review process should set `approved` to true. Keep
private advice and credentials outside these public files. The assembler
checks the declaration, binary binding, archive digest and presence of
files. It cannot determine contractual rights or source completeness.
Review firmware, other bundled code and non-RPM assets separately too.

## Source layout and changes

Unpack `project.tar.gz`, then copy the accompanying `lock.json` over
`MertensiaOS/build-inputs/lock.json`, especially for a staged refresh.
The tree contains project and installer code, assets, manifests, build
and install scripts, Containerfiles, license texts and patches. Follow
[the build guide](building.md) with the matching retained binary inputs.
For a local lock, restore the verified snapshot to `.build/local-rpms`
in its original transaction layout. Keep that snapshot and the pinned
base and tool images separately for replay.

For a Fedora package, unpack its SRPM to inspect its spec, upstream
sources and distribution patches. For a rebuild use the record's
`file` and all `project` paths together. The downstream build scripts
generate the modified specs, apply the patches and select the shipped
subpackages. The downstream SOURCERPM header is a build identifier.
These scripts build binary RPMs only. The local Plasma spec and build
script are the complete defaults package source.

Keep upstream copyright, license, warranty and attribution notices.
The project archive includes both GPL texts and Apache 2.0. For the
reviewed inputs the modification history is:

* AccountsService changed homed enumeration on 2026-10-06 and account
  creation on 2026-10-31. Retain its GPLv3-or-later notices and COPYING.
* GNOME Settings added the Accounts redirect and C/header files on
  2026-11-02 and the System updates integration on 2026-11-05. Preserve
  upstream per-file terms, including GPLv2-or-later and GPLv3-or-later,
  and the added files' GPLv3-or-later headers. The upstream COPYING here
  contains GPLv2. Include GPLv3 with the combined work.
* Skopeo added the Fulcio backport and policy selection on 2026-11-22.
  Preserve the upstream commit attribution in the patch, Apache 2.0
  and bundled terms. Deliver the extracted `SKOPEO-NOTICES.txt` with
  both binaries and source.

The patches add dated file notices on 2026-12-15. Update notices when
making further changes. Keep the upstream license material even when
a subpackage omits it. Review the actual terms, including
[GPLv2 sections 2–3](../LICENSES/GPL-2.0-or-later.txt),
[GPLv3 sections 1, 5–6](../LICENSES/GPL-3.0-or-later.txt) and
[Apache 2.0 section 4](https://www.apache.org/licenses/LICENSE-2.0).
Check installation information requirements for the distribution method
and devices. No private release signing keys belong in the archive.

## Delivery and history

1. Stage the complete directory under an immutable path for the desktop,
   version and artifact digest. Sign or otherwise authenticate the SHA-256
   of `SHA256SUMS` in the release record together with the binary hashes.
   Include the public vendor notices, Skopeo notices and project licenses.
   For offline media supply the corresponding files alongside the binaries.
2. For the shared workflow mirror, use a new immutable HTTPS directory
   containing the union of the verified SRPMs and vendor files for both
   desktops, installers and the retained bundle. Copy only files listed
   by the reviewed assemblies. Abort on any same-name checksum conflict.
   In the flat mirror directory generate `sha256sum -- *.src.rpm *.src.rpm.json *.src.rpm.tar.gz > SHA256SUMS`
   for the current set with Brave. Adjust the globs if exceptions change.
   Set `SOURCE_BASE_URL` to that public directory and `SOURCE_INDEX_SHA256`
   to the reviewed digest of its index. Keep each build's own project
   archive, actual lock, manifest and notices in its release evidence.
3. Provide a clearly labeled **Corresponding source** link beside each
   binary download and in registry release instructions. Offer equivalent
   anonymous access at the same location, without additional charge.
   Include direct links to the project archive, lock, package files and
   authenticated checksums. Where storage is shared, expose a complete
   per-release directory or index mapping the precise immutable files.
   Test anonymous downloads and checksums from a clean client before
   releasing binaries. Never rely solely on expiring CI artifacts.
4. Keep every old version available, including superseded test builds,
   retired tags and installer variants. Back up the objects and signed
   indexes independently, prevent garbage collection, test restoration
   and recheck links periodically. For prior releases start from verified
   historical digests, original checkouts, locks and actual package
   headers. Record unresolved files and suspend affected distribution
   until recovered. A later rebuild does not repair missing old source.

---

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
