MertensiaOS licenses and notices
================================

This directory is /usr/share/licenses/mertensiaos on GNOME, Plasma and
the live installer. Read THIRD_PARTY.md here for sources and changes.

* LICENSE covers MertensiaOS contributions under MIT, including the
  installer, desktop utilities and password module, subject to individual
  file notices. Each upstream component keeps its own terms.
* GPL-2.0-or-later.txt and GPL-3.0-or-later.txt cover the versions of
  the GPL referenced by GNOME Settings and AccountsService changes.
  The Mertensia Accounts integration in Settings is GPL-3.0-or-later.
  Apache-2.0.txt accompanies the Skopeo signer backport.
* Figtree (Copyright 2022 The Figtree Project Authors) is distributed
  under SIL OFL 1.1. See /usr/share/fonts/mertensia/OFL.txt and the copy
  with the font in /usr/share/mertensia/branding/fonts/.
* Spinner artwork copied into the Mertensia Plymouth theme comes from
  plymouth-theme-spinner. See /usr/share/licenses/plymouth/COPYING.
* Brave Origin includes /opt/brave.com/brave-origin/LICENSE. Open
  brave://credits for bundled notices. MPL-2.0.txt also accompanies
  brave-keyring. For Plasma's Qt WebEngine see
  /usr/share/licenses/qt6-qtwebengine/ and the GPL and LGPL texts in
  /usr/share/licenses/qt6-qtbase/.
* shim-COPYRIGHT.txt accompanies the signed shim EFI loader. GRUB
  includes /usr/share/licenses/grub2-common/COPYING.
* Intel-microcode.txt accompanies microcode_ctl's Intel CPU updates.
  For other firmware start with /usr/share/licenses/linux-firmware-whence/WHENCE
  and the individual package directories under /usr/share/licenses/.
  Keep vendor notices, including LICENSE.amd-ucode and LICENCE.nvidia.

List installed packages and their declared licenses in a terminal:
  rpm -qa --qf '%{NAME} %{VERSION}-%{RELEASE} %{LICENSE}\n' | sort
Find an owning package and its marked license files, for example:
  rpm -qf /usr/bin/plymouth
  rpm -qL plymouth
Some subpackages share notices with a parent package. Check the source
package and upstream terms if the license list is empty or ambiguous.
