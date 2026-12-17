# Brave Origin

MertensiaOS includes the native stable Brave Origin RPM. GNOME and Plasma open HTTP,
HTTPS, HTML and XHTML with the upstream `brave-origin.desktop` entry. Choose
another browser in the desktop’s default application settings. Origin stores profiles under
`~/.config/BraveSoftware/Brave-Origin` inside the user's encrypted home.
MertensiaOS passes `--skip-origin-startup-dialog` through both packaged desktop
entries so the free Linux edition opens directly, including on a fresh profile.
The [standalone build](https://brave.com/origin/) omits Brave's product
analytics, usage ping and Web Discovery Project.

## System H.264 support

Both desktops install Fedora's `noopenh264`. It supplies the shared library
interface needed to load native applications, without implementing the codec.
H.264 playback, recording, calls and remote desktop sessions that depend on
that backend can fail or negotiate a different codec. This affects consumers
such as FFmpeg, FreeRDP, libheif and Plasma's Qt WebEngine. Other backends,
including hardware acceleration and applications with bundled codecs, have
their own capabilities. The Brave Origin package and browser policy are
unchanged by this substitution.

## Policies

Root-owned JSON under `/etc/brave/policies/` configures the browser:

| Policy | Value | Enforcement |
| --- | --- | --- |
| `SitePerProcess` | `true` | Mandatory |
| `SafeBrowsingProtectionLevel` | `1` (standard) | Recommended |
| `BackgroundModeEnabled` | `false` | Recommended |
| `SearchSuggestEnabled` | `false` | Recommended |
| `NetworkPredictionOptions` | `2` (disabled) | Recommended |
| `SpellCheckServiceEnabled` | `false` | Recommended |

Open `brave://policy` to see effective policy values and errors. Brave's
managed indicator reflects the local OS policies. Open `brave://sandbox` to
check namespace and seccomp protections, and `brave://process-internals` to
check site isolation. Brave Shields and Brave's other browser features use
upstream defaults. For protected media, use Brave's
[opt-in Widevine download](https://support.brave.app/hc/en-us/articles/360023851591-How-do-I-view-DRM-protected-content).

## Updates and rollback

Brave Origin security fixes reach installed systems through signed bootc releases.
They take effect after a restart. Every four hours, the upstream checker resolves
Brave Origin from its stable repository with RPM signature checks, even
when the Fedora® base digest is unchanged. Release builds install the
verified RPM recorded in the reviewed build-input lock. See
[automatic updates](updates.md) and [releases](releases.md).

An OS rollback also rolls back Origin's executable while keeping the newer
browser profile in the home. Resume browsing on a current patched release.

## Source and redistribution

Run `rpm -q brave-origin brave-keyring` and open `brave://version`. For
1.101.63-1, see the [versioned source and notice sheet](brave-sources.md).
The browser ships the MPL at `/opt/brave.com/brave-origin/LICENSE`. Its
`brave://credits` page contains third-party notices. The image build pins
[Brave's release key](https://brave.com/signing-keys/) at
`DBF1A116C220B8C7164F98230686B78420038257`. Review any rotation before
replacing the checked-in key.

**Public redistribution remains unresolved.** Brave's [Origin FAQ](https://brave.com/origin/)
discusses Linux distributions, and the [Linux instructions](https://brave.com/origin/linux/)
offer free installation. Brave [provides the Linux switch](https://github.com/brave/brave-core/pull/36076)
used here. None of those pages grants general redistribution rights.
[Brave's browser license](https://brave.com/terms-of-use/#brave-browser-license)
covers personal installation and use, preserves applicable open-source rights,
forbids removing or altering marks and proprietary notices and grants no rights
to marks. The [branding downloads](https://brave.com/brave-branding-assets/)
provide artwork. The public materials reviewed contained no Origin OEM or partner
grant for this specific branded distribution. The owner should check for
separate agreements and assess applicable trademark law. See the
[unsent inquiry to Brave](brave-inquiry.md).

### What would be distributed

The shared image installs both RPMs. GNOME uses `gnome-mimeapps.list` and
Plasma copies its web defaults to `/etc/xdg/kde-mimeapps.list`.
[Payload configuration](../scripts/configure-payload.sh) edits all three
Exec lines in each of `brave-origin.desktop` and `com.brave.Origin.desktop`.
Names, icons, arguments and other metadata are retained. The policies above
are separate text files. Describe this as a configured installation of the
original executable. Calling the entire installation unmodified would miss
six launcher edits, including suppression of the first-run donation dialog.

Review every public copy, including the original signed RPMs in the retained
`mertensiaos-integration` build bundle, candidate and instrumented test images,
both editions' bootc images and updates, live installer files and embedded
offline payloads, downloadable media, caches exposed to others and retained
rollback versions. The [refresh workflow](../.github/workflows/refresh-inputs.yml)
can publish the bundle before an OS release. Review [release channels](releases.md)
and downstream mirrors separately. The inspected lock used a local bundle.
This review does not establish the contents of any remote registry.

### Evidence from the staged build

* The signed RPMs are `brave-origin-1.101.63-1.x86_64` (license field
  `Multiple, see https://brave.com/`) and `brave-keyring-1.19-1.noarch`
  (MPL-2.0). The Origin SHA-256 is
  `25d52318c3a56b4cd8baaa318fe0254f48fd826a227bbef08cf598cfdf2823ce`,
  matching [Brave's release asset](https://api.github.com/repos/brave/brave-browser/releases/tags/v1.101.63).
  The executable contains the exact Core and Chromium commit IDs on the
  source sheet. Both annotated Brave tags reported verified signatures on
  GitHub. The keyring spec matches, the updater differs by the packaged
  `/usr/bin/sh` shebang, and the sysctl file and all three fetched public
  keys matched. The keyring has no separate license file. The RPM source
  names are metadata. The corresponding filenames under the repository's
  `x86_64/` returned 404. No complete source RPM or reproducible build was
  established.
* Both refreshed development ISOs in `.build/brand-iso/` had matching
  browser, LICENSE and `resources.pak` bytes in the live root and embedded
  layers. The layers retain the two original launchers and the configured
  versions. Both live roots matched the expected edits and policies. This
  was a file comparison, without booting either ISO.
* The packaged credits and running credits page each showed 776 entries.
  They include Chromium, FFmpeg, OpenH264, libvpx, dav1d, FLAC and Opus.
  Credits can cover optional components. The Brave Ad Block section lists
  noncommercial/share-alike, AGPL, Dandelicence and a Peter Lowe permission
  naming Brave. Identify which lists or compiled data ship versus later
  downloads and confirm downstream rights before relying on those entries.
* The executable contains OpenH264 encoder and FFmpeg decoder identifiers.
  No separate FFmpeg, OpenH264 or Widevine library was found in the RPM.
  With the matching executable on the development host, a headless
  test profile with GPU disabled played H.264 MP4, decoded AAC-LC, encoded and
  decoded ten H.264 frames and completed local H.264 WebRTC loopback.
  No system OpenH264 library was found in the tested library paths. This
  establishes capabilities independently of the system stub. It does not
  identify every active implementation or test DRM or installed desktops.
* Chromium marks [Cisco OpenH264](https://chromium.googlesource.com/chromium/src/+/refs/tags/159.0.8154.59/third_party/openh264/README.chromium)
  shipped and [OpenH264rs](https://chromium.googlesource.com/chromium/src/+/refs/tags/159.0.8154.59/third_party/openh264rs/README.chromium)
  unshipped. The binary nevertheless contains `OpenH264RsVideoEncoder`
  and Rust worker strings. Credits include Cisco's BSD notice but no
  corresponding 2026 Chromium notice for the port. Include the
  [supplemental notices](brave-openh264rs.txt) pending confirmation.
  [Cisco's binary terms](https://www.openh264.org/BINARY_LICENSE.txt)
  concern Cisco-provided modules under specific delivery conditions.
  Do not assume they cover Brave's bundled code. Have the owner assess
  H.264 and AAC patent coverage by territory and distribution model.

### Obligations and evidence to retain

1. Under [MPL 2.0 §§2.3 and 3](https://www.mozilla.org/en-US/MPL/2.0/),
   preserve notices, provide covered source including any covered changes
   under the MPL, tell recipients how to obtain it promptly at no more
   than distribution cost and preserve their source rights. The MPL does
   not generally license marks. A larger work can have other terms. Keep
   the exact editable launchers and build edits available irrespective of
   the classification of each generated file.
2. Preserve the full BSD and other required notices with each distribution.
   For [Chromium's FFmpeg fork](https://chromium.googlesource.com/chromium/third_party/ffmpeg/+/50888952b9399d6f95316f19916d1a8ba31765d5/README.chromium),
   confirm configuration and linkage. Check [LGPL 2.1 §§4–6](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html)
   and [FFmpeg's guidance](https://ffmpeg.org/legal.html). Establish the
   applicable source, modification, debugging and relinking route, including
   object files or equivalent materials if needed. No separate replaceable
   FFmpeg library was evident. A generic upstream link or MPL text alone
   cannot establish compliance.
3. Before publication, the owner should retain matching source snapshots,
   patches, build configuration, required relinking materials and permission
   records by release digest. Provide recipients the verified source paths,
   license texts and complete credits alongside each download or image,
   including offline media and older versions. Check availability over
   time. This repository's standalone export does not install or publish
   those files. No permission is assumed.

### Repeat the local review

Use Python 3.11+, Python Brotli, rpm, rpmkeys, rpm2cpio and GNU cpio.
Allow about 400 MiB of temporary space. Run from the repository root as an
ordinary user. Supply the actual transaction directory and a new export path.

```sh
python3 scripts/check-brave.py .build/local-rpms/brave --export .build/brave-notices
python3 scripts/check-brave.py .build/local-rpms/brave --online
python3 -m unittest tests.unit.test_brave_redistribution
```

The offline check verifies reviewed digests, the project key, RPM signatures,
identities, three inventories, embedded revisions and the full decoded credits.
It extracts selected files without running scriptlets. Add `--image ROOT`
for each unpacked image root to compare the executable, license, credits pack,
launchers and policies. The export includes both launcher pairs. Inspect
credits as HTML source because browser-specific resources may be unavailable
outside Origin. The optional online check requires curl and checks the release
asset, tag targets, Core license, Chromium version and selected dependency
and keyring files. Network errors leave verification incomplete. On updates,
recheck all evidence, revise the source sheet and reviewed hashes together
and repeat both editions. This is a manual audit, independent of release gates.

### Direct download fallback if coverage remains unclear

This is a proposed change requiring owner approval. Keep public artifacts
free of both RPMs, extracted files, logos and cached layers, including the
build bundle and test images. Rebuild from clean inputs, check every layer
and agree on browser defaults and offline behavior before switching.
Removing files in a later layer leaves earlier copies downloadable.

Offer a plain, opt-in download after installation. A local helper could fetch
the current stable x86_64 Origin RPM directly from [Brave's releases](https://github.com/brave/brave-browser/releases)
on the user's device. Verify its release digest and RPM signature against a
reviewed, pinned Brave key in a temporary RPM database. Fail closed on
rotation or downgrade. Extract only `opt/brave.com/brave-origin/` locally
into a private, versioned user directory without scriptlets or elevated
permissions. Launch its `brave-origin` wrapper with the original first-run
flow and register a user desktop entry only with consent. Keep the namespace
sandbox enabled and verify dependencies, policies, sandbox status and both
desktop integrations on the target OS. If offline, defer the download.

Provide a separate signed-package update check at login and daily, verify
before an atomic local switch, prompt for browser restart and handle
revocation and uninstall. bootc would no longer update that copy. This
avoids writing the immutable system tree or depending on package layering.
It requires implementation and testing before use and is not an upstream
support commitment.

## Acceptance checks

The [installed-system ISO probe](testing.md) exercises the upstream launcher
as an unprivileged account. It checks effective policies, namespace and seccomp
sandboxing, site isolation, local HTTP rendering and link navigation, site storage,
and GNOME default handlers and user overrides. The release workflow repeats
this probe after booting the exact signed candidate.

For deeper troubleshooting and periodic desktop compatibility checks, use a
normal installed GNOME session:

1. Open a link from another app on a fresh profile and verify it opens
   directly. Check that **New Window** and **New Incognito Window** also open
   directly when Origin is closed. Check `brave://policy`, `brave://sandbox` and
   the window system in `brave://gpu`. Open a local HTML file, then test
   downloads and uploads.
2. Test password save and retrieval after logout/login, an extension, video
   calls, and PipeWire screen sharing with both approval and cancellation.
   Check ordinary H.264/AAC and opt-in Widevine playback separately.
3. Create distinct browser data in two homed accounts and verify it persists
   separately across a restart. Change the default browser for one account and
   verify the choice survives login and an update.
4. With standard protection enabled, open **Database Manager** in
   `brave://safe-browsing`. After the first scheduled refresh, reload the page
   and verify that the database has populated. Open the phishing and
   malware test pages linked by
   [Brave's Safe Browsing guide](https://support.brave.app/hc/en-us/articles/15222663599629-Safe-Browsing-in-Brave).
   Both should display an interstitial. Record the RPM version and results.

---

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
