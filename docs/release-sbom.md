# Release SBOM and installed notices

Generate evidence from the final local images before distributing them.
Use the matching checkout, including its manifests, licenses and fonts.
The host needs Python 3.10 or later (standard library only), Podman and
access to the image store. The images need Python 3.10 or later at
`/usr/bin/python3` and Fedora RPM with query-format and `-qL` support.
Run as the account that owns the images. These examples use rootful Podman
and the default development tags. Replace the version and image references
with the actual release subjects.

```sh
sudo -n python3 scripts/release-sbom.py --desktop gnome --version 45.1 \
  --image localhost/mertensiaos:base \
  --installer-image localhost/mertensiaos:installer --output output/45.1/sbom
sudo -n python3 scripts/release-sbom.py --desktop plasma --version 45.1 \
  --image localhost/mertensiaos:plasma-base \
  --installer-image localhost/mertensiaos:plasma-installer --output output/45.1/sbom
```

Omit `--installer-image` for a payload-only release. Use a fresh directory
per version. Output names are `mertensiaos-{gnome,plasma}-{payload,installer}.cdx.json`.
The command prints each path. It stages all requested documents before
replacing any matching files. It leaves unrelated files and earlier results
in place. Never publish results from a failed invocation.

Only inspect trusted images. The command resolves each local reference to
an immutable ID, runs [the collector](../scripts/release-inventory.py)
in that image with a read-only root, no network and no pulls, and removes
the temporary container. No host directory is mounted. The command makes
no registry changes. The version is caller supplied. Check the image IDs,
manifest digests, revision and input-lock labels against release records.
A local manifest digest can differ from the pushed digest.

## Reading the evidence

Each [CycloneDX 1.6 JSON](https://cyclonedx.org/docs/1.6/json/) document
describes one container. Validate against the
[official schema](https://github.com/CycloneDX/specification/blob/1.6/schema/bom-1.6.schema.json)
with its sibling SPDX and signature schemas. The metadata component identifies
the edition, role, version and image. Component references include the RPM
name, epoch, version, release and architecture, or the installed file path.

* RPMs come from the installed database, excluding `gpg-pubkey` key records.
  Properties preserve vendor, source RPM, URL and declared license. The
  supplier uses the vendor or MertensiaOS for local rebuilds with a
  `.mertensia` release suffix and no vendor. An absent vendor stays unknown
  otherwise. A source RPM name does not establish source availability.
* RPM license strings are named licenses, including legacy syntax, custom
  references and vague declarations. Never parse these as validated SPDX
  expressions. Missing values remain empty or `(none)` in properties.
  Unknown licenses and suppliers are omitted from the corresponding standard
  fields. Nested components record RPM `bundled(...)` provides with the
  declared versions where available. Their individual licensing is unresolved.
* File components hash regular files at the two applicable manifest destination
  sets, Python application trees, PAM module, selected notices, firmware
  license files, Plasma overrides and wallpaper metadata, and live installer
  configuration and EFI copies. The installer consumes its template and
  removes three payload launchers. Both Figtree copies, including the copy
  under branding, are checked. Spinner copies are matched by name and bytes
  to the upstream theme. Other files without an assigned license carry
  `mertensia:licenseStatus=unresolved`. A missing file version means that
  only the hash identifies those bytes.
* Scope is the final container view. No dependency graph, complete binary
  analysis, complete enumeration of RPM file edits, symlink inventory,
  historical layers, generated ISO boot structures, nested initramfs contents
  or post-install downloads are inferred. The live image precedes embedding
  the payload in the ISO. Retain both documents with the ISO checksum,
  layer audit, matching sources, notices and release identity.

## Failure and maintenance

Invalid arguments, inaccessible images or output paths, unexpected desktop
labels or package set, swapped installer role, RPM or collector errors,
duplicate or empty RPM inventories, missing selected paths, missing spinner
copies, changed project notices or fonts and missing required upstream
notices cause nonzero exit. Unresolved metadata is retained for review.
A successful scan alone cannot establish permission to distribute.

The common payload stages [system/licenses](../system/licenses/) through
the existing system copy and [file manifest](../scripts/payload-files.json).
Both desktops and the live installer inherit the directory. The installer
also reinstalls the font directory. Keep the staged MIT, GPL and Apache
copies byte-identical to the root license and corresponding files under
`LICENSES/`. This layout keeps notice changes independent of the locked RPM
recipe. Update the offline index, third-party summary and expected files
together. Recheck upstream notices whenever packages change, particularly
Intel microcode and shim. See the [inventory review](../THIRD_PARTY.md#refreshed-image-review).

```sh
python3 -m unittest tests.unit.test_release_sbom
python3 scripts/check-source.py
python3 tests/run_tests.py
git diff --check
```
