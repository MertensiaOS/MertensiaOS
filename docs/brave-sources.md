# Brave Origin source and notices for MertensiaOS

For the Linux x86_64
[Origin 1.101.63-1 release](https://github.com/brave/brave-browser/releases/tag/v1.101.63)
and brave-keyring 1.19-1. Check with `rpm -q brave-origin brave-keyring`. These
links provide free access to the identified source revisions. Use the source
notice for your own release if the versions differ.

- [Brave Browser release metadata](https://github.com/brave/brave-browser/tree/17fc6e07a12b735e3948597f5172b0c296da2ea1)
  identifies
  [Brave Core](https://github.com/brave/brave-core/tree/c144fb58e523f3bc40fc4c79ab9b306fc0416063)
  (both tagged `v1.101.63`). See the
  [build instructions](https://github.com/brave/brave-core/blob/c144fb58e523f3bc40fc4c79ab9b306fc0416063/README.md),
  [Core dependencies](https://github.com/brave/brave-core/blob/c144fb58e523f3bc40fc4c79ab9b306fc0416063/DEPS)
  and
  [patches](https://github.com/brave/brave-core/tree/c144fb58e523f3bc40fc4c79ab9b306fc0416063/patches).
- [Chromium 159.0.8154.59](https://chromium.googlesource.com/chromium/src/+/feb46ee808abee961e9321277b70b55697d3f8ad/)
  and its
  [DEPS](https://chromium.googlesource.com/chromium/src/+/feb46ee808abee961e9321277b70b55697d3f8ad/DEPS)
  identify
  [FFmpeg](https://chromium.googlesource.com/chromium/third_party/ffmpeg/+/50888952b9399d6f95316f19916d1a8ba31765d5/),
  [OpenH264](https://chromium.googlesource.com/external/github.com/cisco/openh264/+/1bca62311e447fd9c39fc93de2c4b96cd5ce971c/)
  and
  [OpenH264rs](https://chromium.googlesource.com/chromium/third_party/openh264rs/+/2449f95940a399df7dc6369b71341b7588dfda8c/).
  A dependency pin alone does not establish which code was compiled.
- [Brave keyring recipe and sources](https://github.com/brave/brave-release/tree/ccb3c6240cbf88a157b0f3e1efa3cce087c03fba/rpm)
  include the spec, key retrieval script, updater and sysctl configuration. The
  exact public keys are in the signed RPM under
  `/etc/pki/rpm-gpg/RPM-GPG-KEY-brave*`. Live key downloads may change.
- MertensiaOS leaves the browser executable intact. In both
  `brave-origin.desktop` and `com.brave.Origin.desktop`, the build inserts
  `--skip-origin-startup-dialog` as the first argument after
  `Exec=/usr/bin/brave-origin-stable` on all three Exec lines, retaining the
  remaining arguments. See the
  [Chromium template](https://chromium.googlesource.com/chromium/src/+/feb46ee808abee961e9321277b70b55697d3f8ad/chrome/installer/linux/common/desktop.template)
  and
  [Origin packaging](https://github.com/brave/brave-core/tree/c144fb58e523f3bc40fc4c79ab9b306fc0416063/chromium_src/chrome/installer/linux/common/brave-origin).
  The installed entries in `/usr/share/applications/` and additional policy JSON
  in `/etc/brave/policies/` are editable text.

Covered files remain under the
[Mozilla Public License 2.0](https://www.mozilla.org/en-US/MPL/2.0/). See
`/opt/brave.com/brave-origin/LICENSE` and `brave://credits` for the packaged
license and individual component notices, including FFmpeg and Cisco OpenH264.
See also the [supplemental OpenH264rs notices](brave-openh264rs.txt). Brave and
Brave Origin are names used to identify Brave Software's products. MertensiaOS
is independent and claims no endorsement by Brave.
