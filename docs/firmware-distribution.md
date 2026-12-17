whewr# Firmware distribution review

This review examines the locally retained `localhost/mertensiaos:input-refresh`,
`:plasma-input-refresh`, and `:installer-input-refresh` images. On 17 December
2026 we inspected them in read-only Podman containers with networking disabled.

All three RPM databases report `nvidia-gpu-firmware`, `amd-ucode-firmware`,
`linux-firmware-whence`, and `linux-firmware` version `20261124-1.fc45`, and
`microcode_ctl-2:2.1-76.fc45`. The NVIDIA license, AMD microcode license, and
WHENCE are present in all three images under `/usr/share/licenses/` in the
corresponding package directories. Their SHA-256 hashes respectively are
`bc5225a57f49c5249dcf238e4ae6437811677a2a8a7f579c3d839e058653ee44`,
`2103bd999f77522c5ab5fd35df0579ed00e2a6b885f6f8ebd444e97ffa482991`, and
`783450053f1668b80783e50dc84ddc1dc17379ee80cd3e7f55e8f77d5359cfdc`.

Across each image, `rpm -V --nomtime` passed for all 16 packages built from the
linux-firmware source RPM and for `microcode_ctl`. This compares files to the
local RPM database, ignoring the timestamps changed during image production. It
does not authenticate the database or compare NVIDIA and AMD binaries directly
to upstream files.

## Intel microcode

In each image, all 154 files under `/lib/firmware/intel-ucode/` matched the Git
blob IDs in
[Intel's microcode-20260512 release](https://github.com/intel/Intel-Linux-Processor-Microcode-Data-Files/tree/microcode-20260512)
(tree `98f8d817ca3d560c48ae988bd805d1b53b48a631`). Compare each file by name
under `intel-ucode/` except for `06-4f-01`, which Intel supplies under
`intel-ucode-with-caveats/`. A Git blob ID can be reproduced with
`git hash-object --no-filters FILE`.

The [project copy](../system/licenses/Intel-microcode.txt) matches
[Intel's notice](https://github.com/intel/Intel-Linux-Processor-Microcode-Data-Files/blob/microcode-20260512/license)
after line-ending normalization. All three inspected images predate this
addition and lack the supplemental notice. The
[payload manifest](../scripts/payload-files.json) now installs it under
`/usr/share/licenses/mertensiaos/`. The installer inherits the payload, and the
[SBOM check](../scripts/release-sbom.py) compares the installed file to the
project copy. Verify that path on fresh images and both final installers before
release.

## Release decisions

- The installed
  [NVIDIA license](https://kernel.googlesource.com/pub/scm/linux/kernel/git/firmware/linux-firmware.git/%2B/133355e89e7f0ab5d61e51eaeda6166c1bb3deb3/LICENCE.nvidia)
  section 2.1.2 permits redistribution solely for use on operating systems
  distributed under an OSI-approved open source license, requires unmodified
  binary files and a copy of the license. Other clauses restrict use to
  NVIDIA-designed microprocessors and prohibit reverse engineering and
  translation. Obtain a legal determination for the mixed-license OS and
  distribution model. Do not assume the RPM license identifier resolves it.
  Verify the decompressed firmware against the corresponding upstream release,
  preserve the full license with every distributed copy, and verify its presence
  in the final media. If the conditions cannot be established, exclude the
  affected firmware or obtain appropriate permission.
- The installed AMD microcode license requires its copyright notice and license
  with redistributed software and contains use and reverse-engineering terms.
  Keep the full notice with every distribution containing this firmware and
  check the final media, including independently distributed RPM bundles.
- WHENCE and the main linux-firmware license directory enumerate many distinct
  vendor grants. Presence of these documents does not establish compliance for
  every file. Map the final shipped firmware to WHENCE entries, carry each
  applicable notice, and evaluate restrictions and any source obligations. The
  [upstream submission guidance](https://kernel.googlesource.com/pub/scm/linux/kernel/git/iwlwifi/linux-firmware/+/refs/heads/for-upstream/LICENSE-CRITERIA.md)
  describes the role of WHENCE and vendor licenses.

These checks do not verify initramfs contents, ISO extraction, firmware fetched
later by fwupd, package signatures, or all vendor terms. Repeat them for the
exact artifacts offered to users, including independently distributed RPMs.
