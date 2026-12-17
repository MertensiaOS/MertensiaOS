# Third-party components in MertensiaOS

See README.txt in this directory for installed notices and RPM queries. Project
source and build recipes are at https://github.com/MertensiaOS/MertensiaOS.
Match the build revision and RPM versions to the release evidence.

- GNOME Settings (https://gitlab.gnome.org/GNOME/gnome-control-center) includes
  GPL-3.0-or-later Mertensia Accounts helpers and changes to upstream
  GPL-2.0-or-later and GPL-3.0-or-later files.
- AccountsService
  (https://gitlab.freedesktop.org/accountsservice/accountsservice) includes
  changes to homed enumeration under GPL-3.0-or-later.
- Skopeo (https://github.com/containers/skopeo) includes an Apache-2.0 Fulcio
  signer backport from
  https://github.com/podman-container-tools/container-libs/pull/625.
- Figtree comes from https://github.com/erikdkennedy/figtree. The Plymouth
  spinner and prompt images come from the plymouth-theme-spinner RPM
  (GPL-2.0-or-later). Project-specific artwork is separate.
- Brave Origin's packaged desktop launch commands are modified. The browser and
  keyring come from Brave. Consult the browser credits and
  https://github.com/brave/brave-browser for component information.
- Firmware includes vendor binaries with individual terms. The CPU update notice
  comes from Intel Linux Processor Microcode Data Files, release
  microcode-20260512. The EFI loader notice comes from rhboot/shim 16.1.
  MertensiaOS edits the separate boot entry CSV.
- Media libraries have distinct licensing and patent notices. See
  /usr/share/licenses/{libaom,libdav1d,rav1e-libs,svt-av1-libs,libvpx} and
  /usr/share/licenses/libavcodec-free/. Plasma also includes Chromium components
  in Qt WebEngine.

For other components consult the installed RPM metadata and the matching source
packages. The project MIT license applies only to project contributions.
