# Licensing and third-party components

The root [MIT license](LICENSE) covers MertensiaOS-authored code and
documentation unless a file states otherwise. It does not relicense upstream
source, patches, fonts or packages included in the OS image.

| Files or component                                             | License and source                                                                                                                                                                                                                                                                                                                                                         |
| -------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `system/gnome/cc-mertensia-accounts.c` and `.h`                | GPL-3.0-or-later, as identified by their SPDX headers; [license text](LICENSES/GPL-3.0-or-later.txt). These are compiled into GNOME Settings.                                                                                                                                                                                                                              |
| `system/patches/gnome-control-center-mertensia-accounts.patch` | Changes to [GNOME Settings](https://gitlab.gnome.org/GNOME/gnome-control-center). Upstream files retain their GPL-2.0-or-later or GPL-3.0-or-later notices; [GPLv2](LICENSES/GPL-2.0-or-later.txt) and [GPLv3](LICENSES/GPL-3.0-or-later.txt) texts are included.                                                                                                          |
| `system/patches/accountsservice-homed-enumeration.patch`       | Changes to [AccountsService](https://gitlab.freedesktop.org/accountsservice/accountsservice), licensed GPL-3.0-or-later; [license text](LICENSES/GPL-3.0-or-later.txt).                                                                                                                                                                                                    |
| `system/patches/skopeo-fulcio-build-signer.patch`              | Changes to the Fedora® Skopeo source RPM and a backport from [containers/image](https://github.com/podman-container-tools/container-libs/pull/625), licensed Apache-2.0. [License text](LICENSES/Apache-2.0.txt).                                                                                                                                                          |
| `branding/fonts/Figtree-Variable.ttf`                          | Copyright 2022 The Figtree Project Authors; [SIL Open Font License 1.1](branding/fonts/OFL.txt). [Upstream Figtree](https://github.com/erikdkennedy/figtree).                                                                                                                                                                                                              |
| Fedora packages and their assets                               | Retain each package's licenses and notices. In particular, the Plymouth spinner/prompt assets copied during image construction remain Fedora package assets; see [Plymouth integration](docs/plymouth.md#assets-and-image-integration).                                                                                                                                    |
| Brave Origin stable RPM                                        | The build edits the packaged desktop entries. See the license and third-party notices in `/opt/brave.com/brave-origin/LICENSE` and `brave://credits`. Brave's source is [MPL 2.0](https://www.mozilla.org/en-US/MPL/2.0/), with bundled components under their respective licenses. See [Brave Origin source and redistribution](docs/brave.md#source-and-redistribution). |

The build scripts rebuild Fedora source RPMs for AccountsService, GNOME Settings
and Skopeo with the checked-in patches and helper code. See the
[build guide](docs/building.md) for their integration. Other runtime packages
come from the repositories configured in the Containerfiles; their source and
licensing information is maintained by their upstream and Fedora projects. Build
tools such as Chunkah and the ISO image builder also retain their own licenses.

## Installed notices

Open `/usr/share/licenses/mertensiaos/README.txt` on either desktop or the live
installer. The [offline index](system/licenses/README.txt) and
[component notes](system/licenses/THIRD_PARTY.md) point to local texts and
upstream sources. The common payload copies the MIT, GPL and Apache texts.
Figtree and its OFL appear in both `/usr/share/fonts/mertensia/` and
`/usr/share/mertensia/branding/fonts/`. See the
[artwork review](branding/RIGHTS.md) for the separate provenance questions.

## Refreshed image review

The following observations are from the four local development images used for
the refreshed GNOME and Plasma media. The ISO SHA-256 prefixes are
`6c0c61b4ca15` and `ebac2757f390`. These builds predate the new notice
directory. A read-only SquashFS check found both OFL copies byte-identical to
the repository text in each live tree and its embedded payload layers. None of
those four trees contained the project MIT file at the new path. Regenerate
[release SBOMs](docs/release-sbom.md) and check the rebuilt media before
redistribution.

| Edition | Payload image ID prefix and RPM count | Live image ID prefix and RPM count |
| ------- | ------------------------------------- | ---------------------------------- |
| GNOME   | `d3c8885bf652`, 1,295                 | `9e21a9a53b92`, 1,310              |
| Plasma  | `97e53e633834`, 1,595                 | `1771f6a4ed83`, 1,609              |

Counts exclude RPM key records. The only non-Fedora vendor string was Brave
Software, Inc. Blank vendors included the local rebuilds and
`brave-keyring-1.19-1`. That RPM installs keys, a sysctl file and a key updater
and declares MPL-2.0 without a marked license file. The bundle adds
[the MPL text](system/licenses/MPL-2.0.txt). Review
[Brave Origin](docs/brave.md) separately, including its embedded libraries. In
each image 69 PNGs in the Mertensia Plymouth theme matched the spinner package
byte for byte. The local renders remain separate.

### Firmware and signed boot files

See the [firmware review](docs/firmware-distribution.md) for the local RPM
checks, Intel binary comparisons and remaining distribution questions.

- The four RPM databases include `linux-firmware-20261124-1.fc45`, its WHENCE
  package and 14 vendor subpackages. Start with
  `/usr/share/licenses/linux-firmware-whence/WHENCE` and check each blob against
  the corresponding installed terms. `LicenseRef-Fedora-Firmware` alone does not
  identify a vendor grant. For example, the installed
  `amd-ucode-firmware/LICENSE.amd-ucode` requires carrying its notice. Section
  2.1.2 of `nvidia-gpu-firmware/LICENCE.nvidia` conditions redistribution on
  unmodified binaries, inclusion of the license and the operating system's
  licensing. Verify those conditions for the mixed-license product and any
  downstream repackaging. Both texts were present under `/usr/share/licenses/`.
- `microcode_ctl-2:2.1-76.fc45` supplies Intel CPU binaries and a README. No
  marked license file accompanied them. Its changelog identifies the 20260512
  update. The bundle adds the corresponding
  [Intel notice](https://github.com/intel/Intel-Linux-Processor-Microcode-Data-Files/blob/microcode-20260512/license).
  Verify the individual payloads against that release and preserve the
  unmodified binaries and notice. The similarly named linux-firmware Intel
  license has different text.
- `shim-x64-16.1-7` supplies signed EFI programs without a separate marked
  license. The installer copies them into the boot tree. The bundle adds
  [shim 16.1 COPYRIGHT](https://github.com/rhboot/shim/blob/16.1/COPYRIGHT),
  including the Tianocore attribution. The RPM declares BSD-3-Clause. Reconcile
  that declaration with the upstream notice and check the exact signed build's
  incorporated code and vendor terms before distribution. The project changes
  the separate fallback CSV.

### Other codecs and bundled components

All four contain `noopenh264-2.6.0-5.fc45` and no `openh264` RPM. They also
contain `libavcodec-free-9.0.3-1.fc45`, `libheif-ffmpeg-1.23.7-1.fc45`,
GStreamer free plugins, `libvpx`, `libaom`, `libdav1d`, `rav1e-libs` and
`svt-av1-libs`. Preserve the installed license and patent texts, including
PATENTS or PATENTS.md in the latter four AV1 package directories. Review actual
build flags, enabled features and relevant patent grants for intended
distribution territories. Package names alone establish neither runtime codec
support nor patent clearance.

Plasma also ships `qt6-qtwebengine-6.140.0-2.fc45`, whose RPM declares
`bundled(ffmpeg) = 5.1.2`. The installed LICENSE.Chromium and LICENSE.md under
`/usr/share/licenses/qt6-qtwebengine/` describe only part of the licensing.
Check Chromium credits, FFmpeg configuration, matching sources and
component-specific terms against that build and
[Qt's guidance](https://doc.qt.io/qt-6/qtwebengine-licensing.html). The provide
alone cannot tell which codecs were compiled in. Retain these as review items
when updating the inventory.

## Image redistribution

The earlier installer builds included `fedora-logos`. The
[package terms](https://packages.fedoraproject.org/pkgs/fedora-logos/fedora-logos/)
restrict distribution of its contents to use with unmodified Fedora packages.
The GNOME and Plasma installer images with SHA-256 prefixes `fcf80257dae6` and
`51d5c0311566`, respectively, contained
`/usr/share/fedora-logos/fedora_logo.svg` in both the live filesystem and an
embedded OS image layer. The package license is in
`/usr/share/licenses/fedora-logos/COPYING`.

Do not redistribute those builds or their old RPM bundle. The new recipe uses
[generic-logos](https://packages.fedoraproject.org/pkgs/generic-logos/generic-logos/)
and generic-release with MertensiaOS identity files. Some generic artwork
retains compatibility filenames beginning with `fedora-`. The image audit
compares those files with the generic package digests in every layer. The signed
EFI programs retain their vendor paths. The Plasma edition uses Breeze with a
locally built defaults package that provides the versioned theme dependency.

Check the rebuilt live installer, every distributed image layer and the RPM
bundle before publishing. Deleting a logo in a later layer leaves the original
file in earlier layers. Review the
[Fedora trademark guidelines](https://gitlab.com/fedora/legal/fedora-legal-docs/-/raw/main/modules/ROOT/pages/trademarks.adoc)
before using any project marks.

Before distributing an image, match its package inventory to the corresponding
sources. For the rebuilt packages, retain the exact source RPMs, patches, added
files and build scripts. Provide recipients with the source access and notices
required by each license. An inventory alone does not provide source.

For the exact packages and license expressions in a built image, run:

```sh
sudo podman run --rm localhost/mertensiaos:base rpm -qa --qf '%{NAME}\t%{VERSION}-%{RELEASE}\t%{LICENSE}\n'
```

Package license texts are installed under `/usr/share/licenses/` in the image.
This repository's root license describes the project source, not a single
license for the entire operating-system image. Preserve applicable notices when
redistributing source, fonts or images.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
