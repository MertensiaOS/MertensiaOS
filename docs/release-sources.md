# Release sources

[Production builds](releases.md#corresponding-source-and-release-evidence)
capture `project.tar.gz`, the build's `lock.json` and a `sources.json`
inventory. The project archive includes the patches, build scripts and Plasma
defaults. The inventory maps installed binaries to source packages. Upstream
source files are separate.

## Assemble a local source directory

This optional command uses the `sources/` directory from a verified release as
`EVIDENCE`. Set `MANIFEST_SHA256` to the digest of `sources.json` from the
signed checksums, `CACHE` to a local directory and `DEST` to a new output path.
It uses Python 3.11+, RPM, rpmkeys, rpm2cpio and cpio.

- Copy the AccountsService, GNOME Settings and Skopeo source RPMs from
  `/rpms/*-source/` in the retained bundle into the cache.
- Place matching Brave Origin and keyring source archives in the cache as
  `<source_rpm>.tar.gz`, using the complete keys from `sources.json` including
  `.src.rpm`. Obtain these archives from trusted sources. The tool checks for
  nonempty archives and records their output checksums. It cannot authenticate
  their contents against the binary RPMs.
- Supply the remaining signed Fedora source RPMs in the cache or use HTTPS
  mirrors as shown below. Omit both mirror arguments to work offline.

```sh
python3 scripts/assemble-sources.py --evidence "$EVIDENCE" \
  --sha256 "$MANIFEST_SHA256" --cache "$CACHE" --output "$DEST" \
  --fedora-key /usr/share/pki/rpm-gpg/RPM-GPG-KEY-fedora-45-x86_64 \
  --mirror 'https://dl.fedoraproject.org/pub/fedora/linux/updates/45/Everything/source/tree/Packages/{initial}/{file}' \
  --mirror 'https://dl.fedoraproject.org/pub/fedora/linux/releases/45/Everything/source/tree/Packages/{initial}/{file}'
(cd "$DEST" && sha256sum --check SHA256SUMS)
```

The assembler verifies the project and lock hashes, Fedora signatures and RPM
headers, and the locked checksums of rebuilt source RPMs. It writes the source
files, Skopeo notices and `SHA256SUMS` locally. Provide the matching sources and
notices with the distribution as required by the
[component licenses](../THIRD_PARTY.md).
