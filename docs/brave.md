# Brave Origin

MertensiaOS includes the native stable Brave Origin RPM. GNOME and Plasma open
HTTP, HTTPS, HTML and XHTML with the upstream `brave-origin.desktop` entry.
Choose another browser in the desktop’s default application settings. Origin
stores profiles under `~/.config/BraveSoftware/Brave-Origin` inside the user's
encrypted home. MertensiaOS passes `--skip-origin-startup-dialog` through both
packaged desktop entries so the free Linux edition opens directly, including on
a fresh profile. The [standalone build](https://brave.com/origin/) omits Brave's
product analytics, usage ping and Web Discovery Project.

## System H.264 support

Both desktops install Fedora's `noopenh264`. It supplies the shared library
interface needed to load native applications, without implementing the codec.
H.264 playback, recording, calls and remote desktop sessions that depend on that
backend can fail or negotiate a different codec. This affects consumers such as
FFmpeg, FreeRDP, libheif and Plasma's Qt WebEngine. Other backends, including
hardware acceleration and applications with bundled codecs, have their own
capabilities. The Brave Origin package and browser policy are unchanged by this
substitution.

## Policies

Root-owned JSON under `/etc/brave/policies/` configures the browser:

| Policy                        | Value          | Enforcement |
| ----------------------------- | -------------- | ----------- |
| `SitePerProcess`              | `true`         | Mandatory   |
| `SafeBrowsingProtectionLevel` | `1` (standard) | Recommended |
| `BackgroundModeEnabled`       | `false`        | Recommended |
| `SearchSuggestEnabled`        | `false`        | Recommended |
| `NetworkPredictionOptions`    | `2` (disabled) | Recommended |
| `SpellCheckServiceEnabled`    | `false`        | Recommended |

Open `brave://policy` to see effective policy values and errors. Brave's managed
indicator reflects the local OS policies. Open `brave://sandbox` to check
namespace and seccomp protections, and `brave://process-internals` to check site
isolation. Brave Shields and Brave's other browser features use upstream
defaults. For protected media, use Brave's
[opt-in Widevine download](https://support.brave.app/hc/en-us/articles/360023851591-How-do-I-view-DRM-protected-content).

## Updates and rollback

Brave Origin security fixes reach installed systems through signed bootc
releases. They take effect after a restart. Every four hours, the upstream
checker resolves Brave Origin from its stable repository with RPM signature
checks, even when the Fedora® base digest is unchanged. Release builds install
the verified RPM recorded in the reviewed build-input lock. See
[automatic updates](updates.md) and [releases](releases.md).

An OS rollback also rolls back Origin's executable while keeping the newer
browser profile in the home. Resume browsing on a current patched release.

## Source and redistribution

Run `rpm -q brave-origin brave-keyring` and open `brave://version`. For
1.101.63-1, see the [versioned source and notice sheet](brave-sources.md). The
browser ships the MPL at `/opt/brave.com/brave-origin/LICENSE`. Its
`brave://credits` page contains third-party notices. The image build pins
[Brave's release key](https://brave.com/signing-keys/) at
`DBF1A116C220B8C7164F98230686B78420038257`. Review any rotation before replacing
the checked-in key.

**Public redistribution remains unresolved.** Brave's
[Origin FAQ](https://brave.com/origin/) discusses Linux distributions, and the
[Linux instructions](https://brave.com/origin/linux/) offer free installation.
Brave
[provides the Linux switch](https://github.com/brave/brave-core/pull/36076) used
here. None of those pages grants general redistribution rights.
[Brave's browser license](https://brave.com/terms-of-use/#brave-browser-license)
covers personal installation and use, preserves applicable open-source rights,
forbids removing or altering marks and proprietary notices and grants no rights
to marks. The [branding downloads](https://brave.com/brave-branding-assets/)
provide artwork. The public materials reviewed contained no Origin OEM or
partner grant for this specific branded distribution. The owner should check for
separate agreements and assess applicable trademark law. See the
[unsent inquiry to Brave](brave-inquiry.md).

### Package updates

The [RPM installer](../scripts/locked-rpms.py) verifies Origin and its keyring
against the checked-in Brave signing key. The normal dependency refresh records
the exact RPM filenames, identities and SHA-256 hashes in the build lock. Locked
builds verify those values before installation. The upstream check rejects
downgrades. Routine upgrades need no separate browser version list, credits
digest or edits to the verification code.

The [source sheet](brave-sources.md) records one historical build. For a later
release, use the installed version and the matching upstream release tag. The
browser exposes its own current notices at `brave://credits`. The license
archive includes the browser LICENSE. The [source inventory](release-sources.md)
identifies both vendor RPMs by their locked hashes. It does not verify the
availability of upstream sources or grant permission for redistribution.

Review the actual distribution channels, including retained RPMs, the desktop
launcher changes and the terms of bundled components such as FFmpeg and codecs.
If the browser cannot be bundled, a possible fallback is to offer installation
directly from Brave after setup and exclude it from all distributed images and
bundles.

## Acceptance checks

The [installed-system ISO probe](testing.md) exercises the upstream launcher as
an unprivileged account. It checks effective policies, namespace and seccomp
sandboxing, site isolation, local HTTP rendering and link navigation, site
storage, and GNOME default handlers and user overrides. The release workflow
repeats this probe after booting the exact signed candidate.

For deeper troubleshooting and periodic desktop compatibility checks, use a
normal installed GNOME session:

1. Open a link from another app on a fresh profile and verify it opens directly.
   Check that **New Window** and **New Incognito Window** also open directly
   when Origin is closed. Check `brave://policy`, `brave://sandbox` and the
   window system in `brave://gpu`. Open a local HTML file, then test downloads
   and uploads.
1. Test password save and retrieval after logout/login, an extension, video
   calls, and PipeWire screen sharing with both approval and cancellation. Check
   ordinary H.264/AAC and opt-in Widevine playback separately.
1. Create distinct browser data in two homed accounts and verify it persists
   separately across a restart. Change the default browser for one account and
   verify the choice survives login and an update.
1. With standard protection enabled, open **Database Manager** in
   `brave://safe-browsing`. After the first scheduled refresh, reload the page
   and verify that the database has populated. Open the phishing and malware
   test pages linked by
   [Brave's Safe Browsing guide](https://support.brave.app/hc/en-us/articles/15222663599629-Safe-Browsing-in-Brave).
   Both should display an interstitial. Record the RPM version and results.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
